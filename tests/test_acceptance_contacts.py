from .conftest import accept, finish, key, publish

API = "/api/v1"


def test_publisher_release_reopens_only_the_selected_acceptance(env):
    c, h, _, _ = env
    tid = publish(env)
    aid = accept(env, tid)
    url = f"{API}/acceptances/{aid}/release"
    reason = {"reason": "需要另找一位同学"}
    assert c.post(url, json=reason, headers=key(h["B"])).status_code == 403
    earnings = c.get(f"{API}/me/earnings", headers=h["A"]).json()
    release_key = key(h["A"])
    released = c.post(url, json=reason, headers=release_key)
    assert released.status_code == 200
    assert released.json()["data"]["end_type"] == "PUBLISHER_RELEASE"
    assert c.post(url, json=reason, headers=release_key).headers["Idempotency-Replayed"] == "true"
    reopened = c.get(f"{API}/tasks/{tid}", headers=h["A"]).json()["data"]
    assert reopened["status"] == "OPEN" and reopened["active_acceptance_id"] is None
    assert c.get(f"{API}/me/earnings", headers=h["A"]).json() == earnings

    replacement = accept(env, tid, "C")
    assert c.post(url, json=reason, headers=key(h["A"])).json() == released.json()
    assert c.post(f"{API}/acceptances/{aid}/pickup", headers=key(h["B"])).status_code == 409
    order = c.get(f"{API}/tasks/{tid}", headers=h["A"]).json()["data"]
    assert order["active_acceptance_id"] == replacement

    canceled = c.post(f"{API}/tasks/{tid}/cancel", json=reason, headers=key(h["A"]))
    assert canceled.json()["data"]["status"] == "CANCELED"
    ended = c.get(f"{API}/acceptances/{replacement}", headers=h["A"]).json()["data"]
    assert ended["end_type"] == "PUBLISHER_CANCEL"


def test_release_requires_unpicked_and_unexpired_acceptance(env):
    c, h, _, clock = env
    picked = accept(env, publish(env))
    unpicked = accept(env, publish(env))
    assert c.post(f"{API}/acceptances/{picked}/pickup", headers=key(h["B"])).status_code == 200
    reason = {"reason": "撤销接单"}
    assert c.post(f"{API}/acceptances/{picked}/release", json=reason, headers=key(h["A"])).status_code == 409
    clock.advance(hours=2)
    expired = c.post(f"{API}/acceptances/{unpicked}/release", json=reason, headers=key(h["A"]))
    assert expired.status_code == 409 and expired.json()["error"]["code"] == "TASK_UNAVAILABLE"


def test_contact_requires_consent_from_the_other_party_in_this_acceptance(env):
    c, h, svc, _ = env
    contacts = {"A": "publisher-contact", "B": "acceptor-contact"}
    with svc.store.transaction() as state:
        for sid, contact in contacts.items():
            state.table("student_contacts")[sid] = {"student_id": sid, "contact": contact}
    tid = publish(env, pickup_detail="private pickup code", delivery_detail="private room",
                  items=[{"name": "包裹", "category": "快递", "location_detail": "private locker"}])
    task_url = f"{API}/tasks/{tid}"

    def task_for(sid):
        return c.get(task_url, headers=h[sid]).json()["data"]

    assert task_for("B")["pickup_detail"] == ""
    assert task_for("A")["pickup_detail"] == "private pickup code"
    assert "private pickup code" not in c.get(f"{API}/tasks", headers=h["B"]).text

    aid = accept(env, tid)
    url = f"{API}/acceptances/{aid}/contact"
    assert c.get(url).status_code == 401
    assert c.get(url, headers=h["C"]).status_code == 403
    assert c.get(url, headers=h["admin"]).status_code == 403
    requests = f"{API}/acceptances/{aid}/contact-requests"
    respond = requests + "/respond"
    approve = {"decision": "APPROVE"}
    assert c.post(requests, headers=key(h["C"])).status_code == 403
    initial = c.get(url, headers=h["A"])
    assert initial.json()["data"]["contact"] is None
    assert initial.json()["data"]["can_request"] is True
    assert "no-store" in initial.headers["Cache-Control"]

    created = c.post(requests, headers=key(h["A"]))
    assert created.status_code == 201 and created.json()["data"]["status"] == "PENDING"
    assert contacts["B"] not in created.text
    assert c.post(requests, headers=key(h["A"])).json() == created.json()
    assert c.post(respond, headers=key(h["A"]), json=approve).status_code == 404
    assert c.get(url, headers=h["A"]).json()["data"]["contact"] is None
    received = c.get(url, headers=h["B"]).json()["data"]
    assert received["can_respond"] and received["incoming"]["requester_id"] == "A"

    approved = c.post(respond, headers=key(h["B"]), json=approve)
    assert approved.status_code == 200 and approved.json()["data"]["status"] == "APPROVED"
    assert contacts["B"] not in approved.text
    assert c.get(url, headers=h["A"]).json()["data"]["contact"] == contacts["B"]
    assert c.get(url, headers=h["B"]).json()["data"]["contact"] is None
    assert c.post(requests, headers=key(h["B"])).status_code == 201
    rejected = c.post(respond, headers=key(h["A"]), json={"decision": "REJECT"})
    assert rejected.json()["data"]["status"] == "REJECTED"
    assert c.get(url, headers=h["B"]).json()["data"]["contact"] is None
    assert c.get(url, headers=h["B"]).json()["data"]["can_request"]
    renewed = c.post(requests, headers=key(h["B"]))
    assert renewed.json()["data"]["status"] == "PENDING"
    assert renewed.json()["data"]["responded_at"] is None
    assert c.get(url, headers=h["A"]).json()["data"]["can_respond"]
    changed = c.post(f"{API}/me/contact", headers=key(h["A"]), json={"contact": "updated-contact"})
    assert changed.status_code == 200
    assert c.get(url, headers=h["B"]).json()["data"]["contact"] is None
    assert c.post(respond, headers=key(h["A"]), json=approve).status_code == 200
    assert c.get(url, headers=h["B"]).json()["data"]["contact"] == "updated-contact"
    assert contacts["B"] not in c.get(f"{API}/acceptances/{aid}", headers=h["A"]).text
    assert task_for("B")["delivery_detail"] == "private room"
    assert task_for("B")["package"]["items"][0]["location_detail"] == "private locker"
    assert task_for("C")["delivery_detail"] == ""
    assert task_for("C")["package"]["items"][0]["location_detail"] is None

    release = c.post(f"{API}/acceptances/{aid}/release", json={"reason": "换人"}, headers=key(h["A"]))
    assert release.status_code == 200
    assert c.get(url, headers=h["A"]).json()["data"]["contact"] is None
    replacement = accept(env, tid, "C")
    replacement_url = f"{API}/acceptances/{replacement}/contact"
    assert c.get(replacement_url, headers=h["B"]).status_code == 403
    assert c.get(replacement_url, headers=h["A"]).json()["data"]["contact"] is None
    assert c.get(replacement_url, headers=h["C"]).json()["data"]["contact"] is None
    assert c.post(respond, headers=key(h["B"]), json=approve).status_code == 409
    assert task_for("B")["pickup_detail"] == ""
    assert task_for("C")["pickup_detail"] == "private pickup code"


def test_acceptor_profile_reports_live_credit_and_completed_count(env):
    c, h, _, _ = env
    _, completed = finish(env)
    aid = accept(env, publish(env))
    for acceptance_id in (completed, aid):
        detail = c.get(f"{API}/acceptances/{acceptance_id}", headers=h["A"]).json()["data"]
        assert detail["acceptor_profile"] == {"name": "B", "credit_score": 102, "completed_count": 1}
    assert c.get(f"{API}/acceptances/{aid}", headers=h["C"]).status_code == 403
