from .conftest import accept, finish, key, publish


API = "/api/v1"


def snapshot(env, who):
    c, h, _, _ = env
    return c.get(f"{API}/client-state", headers=h[who]).json()["data"]


def test_approved_appeal_refunds_only_the_appellants_original_order_deductions(env):
    c, h, _, clock = env
    tid = publish(env)
    withdrawn = accept(env, tid)
    assert c.post(f"{API}/acceptances/{withdrawn}/withdraw", headers=key(h["B"]), json={"reason": "退出"}).is_success
    _, aid = finish(env, tid)
    assert c.post(f"{API}/acceptances/{aid}/review", headers=key(h["A"]), json={"rating": "BAD"}).is_success
    assert snapshot(env, "B")["account"]["credit_score"] == 94
    manual = {"student_id": "B", "delta": -2, "reason": "单独核实的事项"}
    uri = f"{API}/admin/credit-adjustments"
    assert c.post(uri, headers=key(h["A"]), json=manual).status_code == 403
    same = key(h["admin"])
    for _ in range(2):
        assert c.post(uri, headers=same, json=manual).status_code == 201
    assert c.post(uri, headers=key(h["admin"]), json={**manual, "delta": 0}).status_code == 422
    clock.advance(seconds=1)
    for expected in (100, 100):
        filed = c.post(f"{API}/appeals", headers=key(h["B"]), json={"task_id": tid, "reason": "复核订单扣分"})
        apid = filed.json()["data"]["appeal_id"]
        url = f"{API}/admin/appeals/{apid}/review"
        headers = key(h["admin"])
        for _ in range(2):
            assert c.post(url, headers=headers, json={"decision": "APPROVE", "resolution": "同意"}).is_success
        state = snapshot(env, "B")
        assert state["account"]["credit_score"] == expected
        entries = state["credit_adjustments"]
        assert sorted(row["score_change"] for row in entries) == [-2, 3, 5]
        assert len({row["original_ledger_id"] for row in entries if row["appeal_id"]}) == 2
    assert snapshot(env, "A")["credit_adjustments"] == []
    assert c.post(uri, headers=key(h["admin"]), json={**manual, "delta": 4}).is_success
    assert snapshot(env, "B")["account"]["credit_score"] == 104


def test_appeal_does_not_refund_a_later_deduction_or_another_person(env):
    c, h, _, clock = env
    tid = publish(env)
    aid = accept(env, tid)
    filed = c.post(f"{API}/appeals", headers=key(h["B"]), json={"task_id": tid, "reason": "订单争议"})
    clock.advance(seconds=1)
    assert c.post(f"{API}/acceptances/{aid}/withdraw", headers=key(h["B"]), json={"reason": "退出"}).is_success
    accept(env, tid)
    assert c.post(f"{API}/tasks/{tid}/cancel", headers=key(h["A"]), json={"reason": "取消"}).is_success
    apid = filed.json()["data"]["appeal_id"]
    result = c.post(f"{API}/admin/appeals/{apid}/review", headers=key(h["admin"]),
                    json={"decision": "APPROVE", "resolution": "申诉成立：恢复被扣信誉分。"})
    assert result.json()["data"]["resolution"] == "申诉成立，本次没有可退回的订单扣分。"
    assert snapshot(env, "B")["account"]["credit_score"] == 95
    assert snapshot(env, "A")["account"]["credit_score"] == 95


def test_notifications_are_persistent_private_and_marked_by_the_recipient(env):
    c, h, _, _ = env
    tid, _ = finish(env)
    notices = snapshot(env, "A")["notifications"]
    assert {row["kind"] for row in notices} >= {"TASK_ACCEPTED", "EVIDENCE_UPLOADED", "ORDER_EVENT", "TASK_COMPLETED"}
    assert all(row["task_id"] == tid and row["student_id"] == "A" for row in notices)
    assert snapshot(env, "C")["notifications"] == []
    assert c.get(f"{API}/client-state").json()["data"]["notifications"] == []
    msg = notices[0]["notification_id"]
    uri = f"{API}/me/notifications/{msg}/read"
    assert c.post(uri, headers=key(h["B"])).status_code == 404
    assert c.post(uri, headers=key(h["A"])).json()["data"]["marked"] == 1
    assert c.post(uri, headers=key(h["A"])).json()["data"]["marked"] == 0
    assert c.post(f"{API}/me/notifications/read-all", headers=key(h["A"])).is_success
    assert all(row["read_at"] for row in snapshot(env, "A")["notifications"])
    assert all(row["read_at"] is None for row in snapshot(env, "B")["notifications"])


def test_admin_broadcast_reaches_all_active_students_and_public_stats_are_real(env):
    c, h, svc, _ = env
    uri = f"{API}/admin/system-messages"
    payload = {"title": "系统更新", "body": "今晚 22:00 将进行短时维护。"}
    assert c.post(uri, headers=key(h["A"]), json=payload).status_code == 403

    same = key(h["admin"])
    for _ in range(2):
        response = c.post(uri, headers=same, json=payload)
        assert response.status_code == 201, response.text
        assert response.json()["data"]["sent_to"] == 4

    for who in ("A", "B", "C", "admin"):
        system_rows = [row for row in snapshot(env, who)["notifications"] if row["kind"] == "SYSTEM"]
        assert [row["title"] for row in system_rows] == ["系统更新"]

    anonymous = c.get(f"{API}/client-state").json()["data"]
    with svc.store.transaction(write=False) as state:
        active_count = sum(row["account_status"] == "ACTIVE" for row in state.table("students").values())
    assert anonymous["public_stats"]["students"] == active_count


def test_deadline_sweep_deduplicates_and_contact_reapplication_notifies_again(env):
    c, h, svc, clock = env
    for who in ("A", "B"):
        assert c.post(f"{API}/me/contact", headers=key(h[who]), json={"contact": "contact-" + who}).is_success
    tid = publish(env)
    aid = accept(env, tid)
    path = f"{API}/acceptances/{aid}/contact-requests"
    assert c.post(path, headers=key(h["B"])).is_success
    assert c.post(path, headers=key(h["B"])).is_success
    assert c.post(path + "/respond", headers=key(h["A"]), json={"decision": "REJECT"}).is_success
    assert c.post(path, headers=key(h["B"])).is_success
    assert [r["kind"] for r in snapshot(env, "A")["notifications"]].count("CONTACT_REQUEST") == 2
    with svc.store.transaction(write=False) as state:
        deadline = state.table("tasks")[tid]["deadline"]
    clock.advance(seconds=(deadline - clock()).total_seconds() - 600)
    svc.expire_due_tasks()
    svc.expire_due_tasks()
    clock.advance(minutes=11)
    svc.expire_due_tasks()
    for who in ("A", "B"):
        kinds = [r["kind"] for r in snapshot(env, who)["notifications"]]
        assert kinds.count("DEADLINE_NEAR") == kinds.count("TASK_TIMEOUT") == 1
