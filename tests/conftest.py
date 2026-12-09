from datetime import datetime, timedelta, timezone
import base64
import uuid

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.main import create_app
from app.security import hash_password

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aF1sAAAAASUVORK5CYII=")


class Clock:
    def __init__(self):
        self.now = datetime(2030, 1, 1, 4, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now += timedelta(**kwargs)


@pytest.fixture(scope="session")
def password_hash():
    return hash_password("Password123!")


@pytest.fixture
def env(password_hash):
    clock = Clock()
    app = create_app(Settings(demo_mode=False, admin_username="admin", admin_password="Admin12345!"), clock=clock)
    svc = app.state.service
    with svc.store.transaction() as s:
        for sid in ["A", "B", "C"]:
            s.table("students")[sid] = dict(student_id=sid, name=sid, password_hash=password_hash,
                registered_at=clock(), account_status="ACTIVE")
        for n in [1, 2]:
            s.table("locations")[n] = dict(location_id=n, name=f"示例地点{n}", longitude=116.3,
                latitude=39.9, location_type="DEMO", description=None)
    with TestClient(app) as client:
        headers = {}
        for sid in ["A", "B", "C", "admin"]:
            r = client.post("/api/v1/auth/login", json={"username": sid,
                "password": "Admin12345!" if sid == "admin" else "Password123!",
                "role": "admin" if sid == "admin" else "student"})
            assert r.status_code == 200, r.text
            headers[sid] = {"Authorization": "Bearer " + r.json()["data"]["access_token"]}
        yield client, headers, svc, clock


def key(headers, value=None):
    return {**headers, "Idempotency-Key": value or str(uuid.uuid4())}


def task_payload(clock, reward=20, **overrides):
    data = dict(title="代领包裹", reward=reward, pickup_location_id=1, pickup_detail="取件柜 A01",
        delivery_location_id=2, delivery_detail="宿舍楼下", available_from=clock().isoformat(),
        deadline=(clock() + timedelta(hours=2)).isoformat(), items=[dict(name="包裹", category="快递", quantity=2)])
    data.update(overrides)
    return data


def publish(env, **overrides):
    c, h, _, clock = env
    r = c.post("/api/v1/tasks", json=task_payload(clock, **overrides), headers=key(h["A"]))
    assert r.status_code == 201, r.text
    return r.json()["data"]["task_id"]


def accept(env, tid, sid="B"):
    c, h, _, _ = env
    r = c.post(f"/api/v1/tasks/{tid}/accept", headers=key(h[sid]))
    assert r.status_code == 201, r.text
    return r.json()["data"]["acceptance_id"]


def pickup_and_deliver(env, aid, sid="B"):
    c, h, _, _ = env
    assert c.post(f"/api/v1/acceptances/{aid}/pickup", headers=key(h[sid])).status_code == 200
    r = c.post(f"/api/v1/acceptances/{aid}/images?stage=DELIVERY", headers=key(h[sid]),
               files={"file": ("proof.png", PNG, "image/png")})
    assert r.status_code == 201, r.text
    r = c.post(f"/api/v1/acceptances/{aid}/deliver", headers=key(h[sid]))
    assert r.status_code == 200, r.text


def finish(env, tid=None):
    c, h, _, _ = env
    tid = tid or publish(env)
    aid = accept(env, tid)
    pickup_and_deliver(env, aid)
    r = c.post(f"/api/v1/acceptances/{aid}/confirm", headers=key(h["A"]))
    assert r.status_code == 200, r.text
    return tid, aid
