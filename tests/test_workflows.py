from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from time import monotonic, sleep

from app.security import Principal
from .conftest import PNG, accept, finish, key, pickup_and_deliver, publish, task_payload


def account(env, who):
    c, h, _, _ = env
    r = c.get("/api/v1/me", headers=h[who])
    assert r.status_code == 200
    return r.json()["data"]


def test_complete_flow_and_review(env):
    c, h, _, _ = env
    tid, aid = finish(env)
    assert account(env, "A") ["total_earned"] == 0
    assert account(env, "B") ["total_earned"] == 20
    r = c.post(f"/api/v1/acceptances/{aid}/review", json={"rating": "GOOD"}, headers=key(h["A"]))
    assert r.status_code == 201
    assert account(env, "B")["credit_score"] == 103
    assert c.get(f"/api/v1/tasks/{tid}", headers=h["A"]).json()["data"]["status"] == "COMPLETED"


def test_publish_replay_and_conflicting_key(env):
    c, h, _, clock = env
    request_headers = key(h["A"], "publish-key-001")
    data = task_payload(clock)
    first = c.post("/api/v1/tasks", json=data, headers=request_headers)
    second = c.post("/api/v1/tasks", json=data, headers=request_headers)
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    assert second.headers["Idempotency-Replayed"] == "true"
    assert account(env, "A")["total_earned"] == 0
    data["reward"] = 30
    r = c.post("/api/v1/tasks", json=data, headers=request_headers)
    assert r.status_code == 409 and r.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_repeated_confirmation_counts_earnings_once(env):
    c, h, _, _ = env
    _, aid = finish(env)
    for _ in range(3):
        assert c.post(f"/api/v1/acceptances/{aid}/confirm", headers=key(h["A"])).status_code == 200
    assert account(env, "B")["total_earned"] == 20
    assert account(env, "B")["credit_score"] == 102
    assert c.get("/api/v1/me/earnings", headers=h["B"]).json()["data"] == {"total_earned": 20}


def test_withdraw_reopens_and_records_history(env):
    c, h, _, _ = env
    tid = publish(env)
    aid = accept(env, tid)
    r = c.post(f"/api/v1/acceptances/{aid}/withdraw", json={"reason": "临时有事"}, headers=key(h["B"]))
    assert r.status_code == 200
    assert account(env, "B")["credit_score"] == 95
    assert account(env, "A")["total_earned"] == 0
    aid2 = accept(env, tid, "C")
    assert aid2 != aid
    # 旧接单请求不能操作后来的接单。
    assert c.post(f"/api/v1/acceptances/{aid}/pickup", headers=key(h["B"])).status_code == 409
    r = c.post(f"/api/v1/tasks/{tid}/cancel", json={"reason": "取消委托"}, headers=key(h["A"]))
    assert r.status_code == 200
    assert account(env, "A")["total_earned"] == 0
    assert account(env, "A")["credit_score"] == 95
    assert c.get(f"/api/v1/tasks/{tid}/acceptances", headers=h["A"]).json()["data"]["total"] == 2


def test_cancel_repeated_never_records_earnings(env):
    c, h, _, _ = env
    tid = publish(env)
    for _ in range(2):
        assert c.post(f"/api/v1/tasks/{tid}/cancel", json={"reason": "取消"}, headers=key(h["A"])).status_code == 200
    assert account(env, "A")["total_earned"] == 0


def test_publish_and_raise_reward_without_a_balance(env):
    c, h, _, _ = env
    task_id = publish(env, reward=1000)
    updated = c.post(f"/api/v1/tasks/{task_id}/reward", json={"reward": 2000}, headers=key(h["A"]))
    assert updated.status_code == 200 and updated.json()["data"]["reward"] == 2000
    assert account(env, "A")["total_earned"] == account(env, "B")["total_earned"] == 0
    finish(env, task_id)
    assert account(env, "A")["total_earned"] == 0
    assert account(env, "B")["total_earned"] == 2000
    finish(env)
    assert account(env, "B")["total_earned"] == 2020


def test_atomic_rollback_when_completion_fails_midway(env, monkeypatch):
    c, h, svc, _ = env
    tid = publish(env)
    aid = accept(env, tid)
    pickup_and_deliver(env, aid)
    def broken(*args, **kwargs):
        raise RuntimeError("模拟订单完成计分失败")
    with monkeypatch.context() as m:
        m.setattr(svc, "credit", broken)
        try:
            svc.execute(Principal("student", "A"), "confirm", {}, "fail-confirm-001", aid)
        except RuntimeError:
            pass
        else:
            assert False, "必须触发模拟故障"
    assert account(env, "A")["total_earned"] == 0
    assert account(env, "B")["total_earned"] == 0
    assert c.get(f"/api/v1/tasks/{tid}", headers=h["A"]).json()["data"]["status"] == "CONFIRMING"
    assert c.post(f"/api/v1/acceptances/{aid}/confirm", headers=key(h["A"], "fail-confirm-001")).status_code == 200


def test_concurrent_acceptance_has_exactly_one_winner(env):
    _, _, svc, _ = env
    tid = publish(env)
    def attempt(sid):
        from app.errors import BusinessError
        try:
            svc.execute(Principal("student", sid), "accept", {}, "concurrent-accept-" + sid, tid)
            return "success"
        except BusinessError as e:
            return e.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, ["B", "C"]))
    assert results.count("success") == 1
    with svc.store.transaction() as s:
        assert len(s.table("acceptances")) == 1


def test_concurrent_confirm_does_not_double_pay(env):
    _, _, svc, _ = env
    tid = publish(env)
    aid = accept(env, tid)
    pickup_and_deliver(env, aid)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda i: svc.execute(Principal("student", "A"), "confirm", {}, f"confirm-race-{i}", aid), range(4)))
    assert account(env, "B")["total_earned"] == 20
    assert account(env, "B")["credit_score"] == 102


def test_reward_can_increase_before_acceptance_only(env):
    c, h, _, _ = env
    tid = publish(env)
    assert c.post(f"/api/v1/tasks/{tid}/reward", json={"reward": 30}, headers=key(h["A"])).status_code == 200
    assert account(env, "A")["total_earned"] == 0
    accept(env, tid)
    assert c.post(f"/api/v1/tasks/{tid}/reward", json={"reward": 40}, headers=key(h["A"])).status_code == 409


def test_order_appeal_review_does_not_change_earnings_or_credit(env):
    c, h, _, _ = env
    tid, _ = finish(env)
    before = account(env, "B")
    data = {"task_id": tid, "reason": "对完成经过有异议", "evidence": "交接时有分歧"}
    filed = c.post("/api/v1/appeals", json=data, headers=key(h["B"]))
    assert filed.status_code == 201
    aid = filed.json()["data"]["appeal_id"]
    matching = c.get(f"/api/v1/appeals?task_id={tid}", headers=h["B"]).json()["data"]
    assert [entry["appeal_id"] for entry in matching["items"]] == [aid]
    assert c.get(f"/api/v1/appeals?task_id={tid + 1}", headers=h["B"]).json()["data"]["total"] == 0
    assert c.post("/api/v1/appeals", json=data, headers=key(h["B"])).status_code == 409
    detail = c.get(f"/api/v1/appeals/{aid}", headers=h["admin"]).json()["data"]
    assert detail["task"]["task_id"] == tid and detail["status"] == "PENDING"
    decision = {"decision": "APPROVE", "resolution": "已核查交接情况"}
    reviewed = c.post(f"/api/v1/admin/appeals/{aid}/review", json=decision, headers=key(h["admin"]))
    assert reviewed.status_code == 200 and reviewed.json()["data"]["status"] == "APPROVED"
    assert account(env, "B") == before


def test_expire_unpicked_only_without_automatic_penalty(env):
    c, h, svc, clock = env
    waiting = publish(env)
    released = publish(env)
    released_acceptance = accept(env, released)
    r = c.post(f"/api/v1/acceptances/{released_acceptance}/release",
               json={"reason": "换人"}, headers=key(h["A"]))
    assert r.status_code == 200
    unpicked = publish(env)
    accept(env, unpicked)
    assert c.get(f"/api/v1/tasks/{unpicked}", headers=h["C"]).json()["data"]["expiry_reason"] is None

    clock.advance(hours=3)
    expired = svc.expire_due_tasks()
    expected = {waiting: "UNACCEPTED", released: "UNACCEPTED", unpicked: "ACCEPTED_NOT_PICKED_UP"}
    assert set(expired["expired_task_ids"]) == set(expected)
    for path, actor, params in (("/api/v1/tasks", "C", {"status": "EXPIRED"}), ("/api/v1/me/tasks", "A", {})):
        items = c.get(path, headers=h[actor], params=params).json()["data"]["items"]
        assert {item["task_id"]: item["expiry_reason"] for item in items} == expected
    for task_id, reason in expected.items():
        task = c.get(f"/api/v1/tasks/{task_id}", headers=h["C"]).json()["data"]
        assert task["status"] == "EXPIRED"
        assert task["expiry_reason"] == reason

    assert account(env, "A")["total_earned"] == 0
    assert account(env, "B")["credit_score"] == 100
    assert svc.expire_due_tasks()["count"] == 0


def test_picked_up_overdue_task_can_finish_but_cannot_be_terminated(env):
    c, h, svc, clock = env
    tid = publish(env)
    aid = accept(env, tid)
    c.post(f"/api/v1/acceptances/{aid}/pickup", headers=key(h["B"]))
    clock.advance(hours=3)
    assert svc.expire_due_tasks()["count"] == 0
    assert c.post(f"/api/v1/tasks/{tid}/cancel", json={"reason": "取消"}, headers=key(h["A"])).status_code == 409
    assert account(env, "A")["total_earned"] == 0
    task = c.get(f"/api/v1/tasks/{tid}", headers=h["A"]).json()["data"]
    assert task["is_overdue"] is True and task["expiry_reason"] is None
    assert c.post(f"/api/v1/acceptances/{aid}/release", json={"reason": "换人"}, headers=key(h["A"])).status_code == 409
    assert c.post(f"/api/v1/acceptances/{aid}/withdraw", json={"reason": "退出"}, headers=key(h["B"])).status_code == 409
    pickup_and_deliver(env, aid)
    done = c.post(f"/api/v1/acceptances/{aid}/confirm", headers=key(h["A"]))
    assert done.status_code == 200 and done.json()["data"]["status"] == "COMPLETED"


def test_background_expiry_ends_only_unpicked_tasks_once(monkeypatch, request):
    monkeypatch.setattr("app.main.TASK_EXPIRY_INTERVAL_SECONDS", 0.02)
    env = request.getfixturevalue("env")
    c, h, svc, clock = env
    waiting = publish(env)
    unpicked = publish(env)
    aid = accept(env, unpicked)
    carrying = publish(env)
    carried = accept(env, carrying)
    assert c.post(f"/api/v1/acceptances/{carried}/pickup", headers=key(h["B"])).status_code == 200

    clock.advance(hours=3)
    limit = monotonic() + 3
    while True:
        status = [c.get(f"/api/v1/tasks/{tid}", headers=h["A"]).json()["data"]["status"]
                  for tid in (waiting, unpicked, carrying)]
        if status[:2] == ["EXPIRED", "EXPIRED"] or monotonic() >= limit:
            break
        sleep(0.02)

    assert status == ["EXPIRED", "EXPIRED", "PICKED_UP"]
    assert c.get(f"/api/v1/acceptances/{aid}", headers=h["B"]).json()["data"]["end_type"] == "TIMEOUT"
    assert account(env, "A")["total_earned"] == account(env, "B")["total_earned"] == 0
    assert account(env, "A")["credit_score"] == 100
    assert svc.expire_due_tasks()["count"] == 0
