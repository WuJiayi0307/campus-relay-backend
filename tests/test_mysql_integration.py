"""Run only against a freshly imported, disposable MySQL database."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from threading import Barrier

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.main import create_app
from app.mysql_store import SqlTable, connect, sql_value
from app.security import Principal
from .conftest import PNG, key

pytestmark = pytest.mark.skipif(os.getenv("RUN_MYSQL_TESTS") != "1",
                                reason="requires a freshly imported disposable MySQL database")
API = "/api/v1"


def login(client, username, role="student"):
    password = "sjk100" if role == "admin" else "RucDemo!2026"
    response = client.post(f"{API}/auth/login", json=dict(username=username, role=role, password=password))
    assert response.status_code == 200, response.text
    return {"Authorization": "Bearer " + response.json()["data"]["access_token"]}


def task_data():
    return dict(title="MySQL 集成测试", reward=3, pickup_location_id=62, pickup_detail="测试取件地",
                delivery_location_id=87, delivery_detail="测试送达地",
                deadline=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
                items=[dict(name="测试物品", category="测试", quantity=2)])


def test_mysql_dataset_writes_rollback_and_restart(monkeypatch):
    settings = Settings.from_env()
    assert settings.storage == "mysql"
    app = create_app(settings)
    second_app = create_app(settings)
    with connect(settings) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT task_id FROM Task WHERE status IN ('OPEN','ACCEPTED') AND deadline<=%s LIMIT 1",
                       (sql_value(datetime.now(timezone.utc)),))
        due = cursor.fetchone()
    with TestClient(app) as client:
        a = login(client, "S000002")
        bidders = [(sid, login(client, sid)) for sid in ("S000001", "S000003")]
        admin = login(client, "admin_zyc", "admin")
        assert client.get("/health").json()["data"]["persistent"] is True
        if due:
            expired = client.get(f"{API}/tasks/{due['task_id']}", headers=a).json()["data"]
            assert expired["status"] == "EXPIRED" and expired["active_acceptance_id"] is None
        locations = client.get(f"{API}/locations", headers=a).json()["data"]["items"]
        assert len(locations) == 87 and {62, 87} <= {loc["location_id"] for loc in locations}
        task_page = client.get(f"{API}/tasks?status=COMPLETED&limit=1", headers=a).json()["data"]
        assert task_page["total"] == 1250
        item = next(item for item in task_page["items"][0]["package"]["items"] if item["images"])
        assert item["quantity"] == 1
        im = client.get(item["images"][0]["file_path"], headers=a)
        assert im.status_code == 200 and im.headers["Content-Type"] == "image/svg+xml"
        assert client.get(f"{API}/appeals", headers=admin).status_code == 200
        before_a = client.get(f"{API}/me/earnings", headers=a).json()["data"]["total_earned"]
        payload = task_data()
        publish_headers = key(a)
        published = client.post(f"{API}/tasks", json=payload, headers=publish_headers)
        assert published.status_code == 201, published.text
        task_id = published.json()["data"]["task_id"]
        assert task_id > 2000
        reward = client.post(f"{API}/tasks/{task_id}/reward", json={"reward": 5}, headers=key(a))
        assert reward.status_code == 200, reward.text
        assert client.get(f"{API}/tasks/{task_id}", headers=a).json()["data"]["package"]["items"][0]["quantity"] == 2

        barrier = Barrier(2)

        def race(app_and_bidder):
            instance, (sid, headers) = app_and_bidder
            with TestClient(instance) as bidder:
                barrier.wait(timeout=5)
                return sid, headers, bidder.post(f"{API}/tasks/{task_id}/accept", headers=key(headers))

        with ThreadPoolExecutor(2) as workers:
            raced = list(workers.map(race, zip((app, second_app), bidders)))
        assert sorted(r.status_code for _, _, r in raced) == [201, 409]
        sid, b, accepted = next(v for v in raced if v[2].status_code == 201)
        before_b = client.get(f"{API}/me", headers=b).json()["data"]
        aid = accepted.json()["data"]["acceptance_id"]
        assert client.post(f"{API}/acceptances/{aid}/pickup", headers=key(b)).status_code == 200
        image = client.post(f"{API}/acceptances/{aid}/images?stage=DELIVERY", headers=key(b),
                            files={"file": ("proof.png", PNG, "image/png")})
        assert image.status_code == 201, image.text
        assert client.post(f"{API}/acceptances/{aid}/deliver", headers=key(b)).status_code == 200

        flush = SqlTable.flush

        def fail_after_completion(table):
            flush(table)
            if table.name == "CreditLedger":
                raise RuntimeError("intentional failure after completion writes")

        with monkeypatch.context() as patch:
            patch.setattr(SqlTable, "flush", fail_after_completion)
            with pytest.raises(RuntimeError, match="intentional failure"):
                app.state.service.execute(Principal("student", "S000002"), "confirm", {}, "rollback-test", aid)
        assert client.get(f"{API}/me", headers=b).json()["data"] == before_b
        assert client.get(f"{API}/tasks/{task_id}", headers=a).json()["data"]["status"] == "CONFIRMING"

        confirm_headers = key(a, "rollback-test")
        confirmed = client.post(f"{API}/acceptances/{aid}/confirm", headers=confirm_headers)
        assert confirmed.status_code == 200, confirmed.text
        assert client.get(f"{API}/me/earnings", headers=a).json()["data"]["total_earned"] == before_a
        filed = client.post(f"{API}/appeals", json={"task_id": task_id, "reason": "检查订单申诉"}, headers=key(b))
        assert filed.status_code == 201
        reviewed = client.post(f"{API}/admin/appeals/{filed.json()['data']['appeal_id']}/review",
                               json={"decision": "APPROVE", "resolution": "已处理"}, headers=key(admin))
        assert reviewed.status_code == 200

    with TestClient(create_app(settings)) as restarted:
        replay = restarted.post(f"{API}/tasks", json=payload, headers=publish_headers)
        assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == published.json()
        assert restarted.post(f"{API}/acceptances/{aid}/confirm", headers=confirm_headers).json() == confirmed.json()
        assert restarted.post(f"{API}/acceptances/{aid}/confirm", headers=key(a)).status_code == 200
        wallet = restarted.get(f"{API}/me", headers=b).json()["data"]
        assert wallet["total_earned"] == before_b["total_earned"] + 5
        assert wallet["credit_score"] == before_b["credit_score"] + 2
        assert restarted.get(image.json()["data"]["file_path"], headers=b).content == PNG

    with connect(settings) as connection, connection.cursor() as cursor:
        cursor.execute("""SELECT COUNT(*) AS n FROM information_schema.TABLES
            WHERE TABLE_SCHEMA=DATABASE() AND lower(TABLE_NAME) IN
            ('transaction','currencyledger','studentaccount','appealcredit','backendappealdecision')""")
        assert cursor.fetchone()["n"] == 0
        cursor.execute("""SELECT SUM(t.reward) AS earned FROM TaskAcceptance a
            JOIN Task t ON t.task_id=a.task_id
            WHERE a.acceptor_id=%s AND a.end_type='COMPLETED' AND t.status='COMPLETED'""", (sid,))
        assert int(cursor.fetchone()["earned"]) == before_b["total_earned"] + 5
        cursor.execute("""SELECT COUNT(*) AS n FROM Appeal a WHERE a.task_id IS NULL""")
        assert cursor.fetchone()["n"] == 0
        cursor.execute("SELECT item_count FROM `ItemPackageCount` WHERE task_id=%s", (task_id,))
        assert cursor.fetchone()["item_count"] == 2


def test_contact_and_release_persist_in_mysql():
    settings = Settings.from_env()
    api = create_app(settings)
    with TestClient(api) as client:
        a = login(client, "S000002")
        student = dict(student_id="CONTACT_TEST", name="测试接单同学",
                       password="ContactTest123!", contact="contact-demo")
        registered = client.post(f"{API}/auth/register", json=student)
        assert registered.status_code == 201 and student["contact"] not in registered.text
        logged_in = client.post(f"{API}/auth/login", json={
            "username": student["student_id"], "password": student["password"],
        })
        assert logged_in.status_code == 200
        b = {"Authorization": "Bearer " + logged_in.json()["data"]["access_token"]}
        published = client.post(f"{API}/tasks", json=task_data(), headers=key(a))
        assert published.status_code == 201, published.text
        tid = published.json()["data"]["task_id"]
        accepted = client.post(f"{API}/tasks/{tid}/accept", headers=key(b))
        assert accepted.status_code == 201, accepted.text
        aid = accepted.json()["data"]["acceptance_id"]
        contact_url = f"{API}/acceptances/{aid}/contact"
        assert client.get(contact_url, headers=a).json()["data"]["contact"] is None
        requests = f"{API}/acceptances/{aid}/contact-requests"
        assert client.post(requests, headers=key(a)).status_code == 201
        assert client.get(contact_url, headers=a).json()["data"]["contact"] is None
        approval = client.post(requests + "/respond", headers=key(b), json={"decision": "APPROVE"})
        assert approval.status_code == 200 and student["contact"] not in approval.text

    with TestClient(create_app(settings)) as restarted:
        shared = restarted.get(contact_url, headers=a).json()["data"]
        assert shared["contact"] == student["contact"]
        detail = restarted.get(f"{API}/acceptances/{aid}", headers=a).json()["data"]
        assert detail["acceptor_profile"] == {"name": student["name"], "credit_score": 100, "completed_count": 0}
        release = restarted.post(f"{API}/acceptances/{aid}/release",
                                 json={"reason": "测试换人"}, headers=key(a))
        assert release.status_code == 200 and release.json()["data"]["end_type"] == "PUBLISHER_RELEASE"
        assert restarted.get(contact_url, headers=a).json()["data"]["contact"] is None
        assert restarted.get(f"{API}/tasks/{tid}", headers=a).json()["data"]["status"] == "OPEN"
