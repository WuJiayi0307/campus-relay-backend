from .conftest import accept, finish, key, publish


API = "/api/v1"


def test_close_is_private_blocks_unfinished_work_and_revokes_sessions(env):
    c, h, svc, _ = env
    sid = "B"
    credentials = {"username": sid, "password": "Password123!"}
    other = c.post(f"{API}/auth/login", json=credentials).json()["data"]["access_token"]
    assert c.post(f"{API}/me/contact", headers=key(h[sid]), json={"contact": "new-contact"}).status_code == 200
    tid = publish(env)
    aid = accept(env, tid, sid)
    close = f"{API}/me/close"
    assert c.post(close).status_code == 401
    assert c.post(close, headers=key(h[sid])).status_code == 409
    assert c.post(close, headers=key(h["A"])).status_code == 409
    assert c.post(f"{API}/acceptances/{aid}/withdraw", headers=key(h[sid]), json={"reason": "退出"}).status_code == 200
    assert c.post(close, headers=key(h[sid])).json()["data"]["closed"]
    assert c.get(f"{API}/me", headers=h[sid]).status_code == 401
    assert c.get(f"{API}/me", headers={"Authorization": "Bearer " + other}).status_code == 401
    assert c.post(f"{API}/auth/login", json=credentials).status_code == 401
    with svc.store.transaction(write=False) as state:
        assert state.table("student_contacts").get(sid) is None
        assert state.table("students")[sid]["name"] == "已注销用户"
        assert state.table("acceptances")[aid]["end_type"] == "AGENT_WITHDRAW"
    assert c.get(f"{API}/me", headers=h["A"]).status_code == 200


def test_pending_appeal_blocks_closure(env):
    c, h, _, _ = env
    tid, _ = finish(env)
    assert c.post(f"{API}/appeals", headers=key(h["A"]), json={"task_id": tid, "reason": "复核"}).status_code == 201
    assert c.post(f"{API}/me/close", headers=key(h["A"])).json()["error"]["code"] == "ACCOUNT_HAS_PENDING_APPEALS"
