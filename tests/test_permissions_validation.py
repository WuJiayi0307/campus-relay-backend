from datetime import timedelta

import pytest

from .conftest import PNG, accept, finish, key, publish, task_payload


def test_auth_required_and_session_logout(env):
    c, h, _, _ = env
    assert c.get("/api/v1/tasks").status_code == 401
    assert c.get("/api/v1/tasks", headers={"Authorization": "Bearer invalid"}).status_code == 401
    assert c.post("/api/v1/auth/logout", headers=h["A"]).status_code == 200
    assert c.get("/api/v1/me", headers=h["A"]).status_code == 401


def test_session_expiry(env):
    c, h, _, clock = env
    clock.advance(hours=8761)
    assert c.get("/api/v1/me", headers=h["A"]).status_code == 401


def test_registration_starts_with_zero_earnings_and_no_admin_privilege(env):
    c, h, _, _ = env
    data = {"student_id": "NEW001", "name": "新同学", "password": "New12345!"}
    for missing_contact in (data, {**data, "contact": "   "}):
        assert c.post("/api/v1/auth/register", json=missing_contact).status_code == 422
    data["contact"] = "example-contact"
    r = c.post("/api/v1/auth/register", json=data)
    assert r.status_code == 201 and "password" not in r.text and data["contact"] not in r.text
    assert c.post("/api/v1/auth/register", json=data).status_code == 409
    token = c.post("/api/v1/auth/login", json={"username": "NEW001", "password": "New12345!"}).json()["data"]["access_token"]
    assert c.get("/api/v1/me", headers={"Authorization": "Bearer " + token}).json()["data"]["total_earned"] == 0
    assert c.post("/api/v1/auth/register", json={**data, "student_id": "NEW002", "role": "admin"}).status_code == 422


def test_self_accept_and_unauthorized_mutations(env):
    c, h, _, _ = env
    tid = publish(env)
    assert c.post(f"/api/v1/tasks/{tid}/accept", headers=key(h["A"])).status_code == 403
    aid = accept(env, tid)
    assert c.post(f"/api/v1/tasks/{tid}/cancel", json={"reason": "越权"}, headers=key(h["C"])).status_code == 403
    assert c.post(f"/api/v1/acceptances/{aid}/pickup", headers=key(h["C"])).status_code == 403
    assert c.post(f"/api/v1/acceptances/{aid}/confirm", headers=key(h["B"])).status_code == 403
    assert c.get(f"/api/v1/acceptances/{aid}", headers=h["C"]).status_code == 403
    assert c.get("/api/v1/admin/appeals", headers=h["A"]).status_code == 403


def test_credit_score_is_visible_without_limiting_order_participation(env):
    c, h, svc, clock = env
    with svc.store.transaction() as state:
        for sid in ("A", "B"):
            svc.add(state, "credit_ledger", "credit_ledger_id", student_id=sid,
                    score_change=-90, reason="历史信用记录", created_at=clock())
    tid = publish(env)
    task = c.get(f"/api/v1/tasks/{tid}", headers=h["B"]).json()["data"]
    assert task["publisher_profile"] == {"name": "A", "credit_score": 10}
    aid = accept(env, tid)
    detail = c.get(f"/api/v1/acceptances/{aid}", headers=h["A"]).json()["data"]
    assert detail["acceptor_profile"]["credit_score"] == 10


def test_delivery_requires_pickup_and_proof_and_private_image(env):
    c, h, _, _ = env
    tid = publish(env)
    aid = accept(env, tid)
    assert c.post(f"/api/v1/acceptances/{aid}/deliver", headers=key(h["B"])).status_code == 409
    assert c.post(f"/api/v1/acceptances/{aid}/confirm", headers=key(h["A"])).status_code == 409
    assert c.post(f"/api/v1/acceptances/{aid}/pickup", headers=key(h["B"])).status_code == 200
    assert c.post(f"/api/v1/acceptances/{aid}/deliver", headers=key(h["B"])).json()["error"]["code"] == "DELIVERY_EVIDENCE_REQUIRED"
    r = c.post(f"/api/v1/acceptances/{aid}/images?stage=DELIVERY", headers=key(h["B"]), files={"file": ("p.png", PNG)})
    image_url = r.json()["data"]["file_path"]
    assert c.get(image_url, headers=h["A"]).content == PNG
    assert c.get(image_url, headers=h["C"]).status_code == 403
    assert c.get(image_url).status_code == 401


def test_bad_image_is_rejected(env):
    c, h, _, _ = env
    tid = publish(env)
    item_id = c.get(f"/api/v1/tasks/{tid}", headers=h["A"]).json()["data"]["package"]["items"][0]["item_id"]
    r = c.post(f"/api/v1/items/{item_id}/images", headers=key(h["A"]), files={"file": ("fake.png", b"<script>bad</script>", "image/png")})
    assert r.status_code == 422


def test_image_upload_is_idempotent(env):
    c, h, _, _ = env
    tid = publish(env)
    item_id = c.get(f"/api/v1/tasks/{tid}", headers=h["A"]).json()["data"]["package"]["items"][0]["item_id"]
    headers = key(h["A"], "image-same-request")
    responses = [c.post(f"/api/v1/items/{item_id}/images", headers=headers,
                       files={"file": ("p.png", PNG)}) for _ in range(2)]
    assert all(r.status_code == 201 for r in responses)
    assert responses[0].json() == responses[1].json()


@pytest.mark.parametrize("field,value", [("reward", -1), ("reward", True), ("reward", "20"),
                                        ("items", []), ("title", "  "), ("publisher_id", "C"),
                                        ("pickup_location_id", 0)])
def test_invalid_task_input(env, field, value):
    c, h, _, clock = env
    data = task_payload(clock)
    data[field] = value
    assert c.post("/api/v1/tasks", json=data, headers=key(h["A"])).status_code == 422


def test_naive_datetime_and_missing_idempotency_key(env):
    c, h, _, clock = env
    data = task_payload(clock)
    assert c.post("/api/v1/tasks", json=data, headers=h["A"]).status_code == 422
    data["available_from"] = "2030-01-01T04:00:00"
    assert c.post("/api/v1/tasks", json=data, headers=key(h["A"])).status_code == 422
    assert c.get("/api/v1/tasks?limit=101", headers=h["A"]).status_code == 422
    assert c.get("/api/v1/tasks/-1", headers=h["A"]).status_code == 422
    assert c.get("/api/v1/tasks/999", headers=h["A"]).status_code == 404


def test_pickup_cannot_be_early_and_optional_window_is_enforced(env):
    c, h, _, clock = env
    tid = publish(env, available_from=(clock() + timedelta(minutes=30)).isoformat(),
                  pickup_windows=[{"date": "2030-01-01", "start_minute": 13 * 60}])
    aid = accept(env, tid)
    assert c.post(f"/api/v1/acceptances/{aid}/pickup", headers=key(h["B"])).status_code == 409
    clock.advance(minutes=40)
    assert c.post(f"/api/v1/acceptances/{aid}/pickup", headers=key(h["B"])).json()["error"]["code"] == "OUTSIDE_PICKUP_WINDOW"
    clock.advance(minutes=20)
    assert c.post(f"/api/v1/acceptances/{aid}/pickup", headers=key(h["B"])).status_code == 200


def test_review_only_once_and_only_by_publisher(env):
    c, h, _, _ = env
    _, aid = finish(env)
    assert c.post(f"/api/v1/acceptances/{aid}/review", json={"rating": "GOOD"}, headers=key(h["B"])).status_code == 403
    for expected in [201, 409]:
        assert c.post(f"/api/v1/acceptances/{aid}/review", json={"rating": "NEUTRAL"}, headers=key(h["A"])).status_code == expected
    assert c.get("/api/v1/me", headers=h["B"]).json()["data"]["credit_score"] == 102


def test_appeal_requires_order_participation_and_admin_reviews(env):
    c, h, _, _ = env
    tid = publish(env)
    assert c.post("/api/v1/appeals", json={"reason": "无目标"}, headers=key(h["A"])).status_code == 422
    data = {"task_id": tid, "reason": "订单问题"}
    assert c.post("/api/v1/appeals", json=data, headers=key(h["B"])).status_code == 403
    accept(env, tid)
    r = c.post("/api/v1/appeals", json=data, headers=key(h["B"]))
    assert r.status_code == 201
    apid = r.json()["data"]["appeal_id"]
    assert c.get(f"/api/v1/appeals/{apid}", headers=h["C"]).status_code == 403
    r = c.post(f"/api/v1/admin/appeals/{apid}/review", json={"decision": "REJECT", "resolution": "不通过"}, headers=key(h["B"]))
    assert r.status_code == 403
    assert c.post("/api/v1/appeals", json=data, headers=key(h["A"])).status_code == 201


def test_map_counts_only_open_unexpired_tasks(env):
    c, h, _, clock = env
    tid = publish(env)
    result = c.get("/api/v1/map/task-counts", headers=h["A"]).json()["data"]["items"]
    assert next(x for x in result if x["location_id"] == 1)["open_task_count"] == 1
    accept(env, tid)
    result = c.get("/api/v1/map/task-counts", headers=h["A"]).json()["data"]["items"]
    assert next(x for x in result if x["location_id"] == 1)["open_task_count"] == 0


def test_cors_and_openapi_contract(env):
    c, h, _, _ = env
    r = c.options("/api/v1/tasks", headers={"Origin": "http://localhost:5173",
        "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "Authorization,Idempotency-Key"})
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] == "http://localhost:5173"
    schema = c.get("/openapi.json").json()
    operation = schema["paths"]["/api/v1/tasks"]["post"]
    assert any(p["name"] == "Idempotency-Key" and p["required"] for p in operation["parameters"])
    assert operation["security"]


def test_ready_now_uses_server_time(env):
    c, h, _, clock = env
    data = task_payload(clock)
    del data["available_from"]
    r = c.post("/api/v1/tasks", json=data, headers=key(h["A"]))
    assert r.status_code == 201
    aid = accept(env, r.json()["data"]["task_id"])
    assert c.post(f"/api/v1/acceptances/{aid}/pickup", headers=key(h["B"])).status_code == 200
