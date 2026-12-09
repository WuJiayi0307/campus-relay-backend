import pytest

from scripts.provision_admins import provision
from .conftest import accept, key, pickup_and_deliver, publish, task_payload


def test_admin_can_use_orders_and_only_reviews_unrelated_appeals(env):
    client, headers, _, clock = env
    admin = headers["admin"]
    profile = client.get("/api/v1/me", headers=admin).json()["data"]
    assert profile["username"] == "admin"
    assert profile["total_earned"] == 0 and profile["credit_score"] == 100

    created = client.post("/api/v1/tasks", headers=key(admin), json=task_payload(clock))
    assert created.status_code == 201, created.text
    own_task = created.json()["data"]
    assert own_task["publisher_id"] == profile["student_id"]
    assert client.post(f"/api/v1/tasks/{own_task['task_id']}/accept", headers=key(admin)).status_code == 403

    other_task = publish(env)
    acceptance_id = accept(env, other_task, "admin")
    pickup_and_deliver(env, acceptance_id, "admin")
    assert client.post(f"/api/v1/acceptances/{acceptance_id}/confirm", headers=key(headers["A"])).status_code == 200
    assert client.get("/api/v1/me", headers=admin).json()["data"]["total_earned"] == 20
    assert client.get("/api/v1/me/acceptances", headers=admin).json()["data"]["total"] == 1
    assert client.get("/api/v1/me/tasks", headers=admin).json()["data"]["total"] == 1

    own_appeal = client.post("/api/v1/appeals", headers=key(admin),
                             json={"task_id": other_task, "reason": "我的配送申诉"})
    assert own_appeal.status_code == 201
    unrelated_task = publish(env)
    unrelated_acceptance = accept(env, unrelated_task)
    assert client.get(f"/api/v1/acceptances/{unrelated_acceptance}", headers=admin).status_code == 403
    assert client.get(f"/api/v1/tasks/{unrelated_task}", headers=admin).json()["data"]["pickup_detail"] == ""
    unrelated_appeal = client.post("/api/v1/appeals", headers=key(headers["A"]),
                                   json={"task_id": unrelated_task, "reason": "委托申诉"})
    assert unrelated_appeal.status_code == 201

    own_id = own_appeal.json()["data"]["appeal_id"]
    unrelated_id = unrelated_appeal.json()["data"]["appeal_id"]
    personal = client.get("/api/v1/appeals", headers=admin).json()["data"]["items"]
    assert [row["appeal_id"] for row in personal] == [own_id]
    management = client.get("/api/v1/admin/appeals", headers=admin).json()["data"]["items"]
    assert {row["appeal_id"]: row["can_review"] for row in management} == {own_id: False, unrelated_id: True}
    assert client.get("/api/v1/admin/appeals", headers=headers["A"]).status_code == 403

    decision = {"decision": "APPROVE", "resolution": "审核通过"}
    assert client.post(f"/api/v1/admin/appeals/{own_id}/review", headers=key(admin), json=decision).status_code == 403
    reviewed = client.post(f"/api/v1/admin/appeals/{unrelated_id}/review", headers=key(admin), json=decision)
    assert reviewed.status_code == 200
    assert reviewed.json()["data"]["reviewer_id"] == profile["admin_id"]


def test_provisioning_creates_one_link_keeps_contact_on_student_and_rolls_back(env, password_hash):
    client, _, service, _ = env
    record = {"username": "新增管理员", "password_hash": password_hash, "contact": "provided-contact"}
    assert provision(service, [record]) == (1, 2)
    assert provision(service, [record]) == (0, 2)
    with pytest.raises(ValueError, match="联系方式"):
        provision(service, [{**record, "username": "应当回滚"}, {**record, "contact": "conflict"}])

    login = {"username": record["username"], "password": "Password123!", "role": "admin"}
    response = client.post("/api/v1/auth/login", json=login)
    assert response.status_code == 200
    profile = response.json()["data"]["user"]
    assert "contact" not in profile
    student_id = profile["student_id"]
    with service.store.transaction(write=False) as state:
        assert len(state.table("admins")) == 2
        linked = state.table("admin_students")[profile["admin_id"]]
        assert linked["student_id"] == student_id
        assert state.table("student_contacts")[student_id]["contact"] == record["contact"]
    assert client.post("/api/v1/auth/login", json={**login, "username": student_id, "role": "student"}).status_code == 401
