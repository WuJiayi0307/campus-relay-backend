from .conftest import accept, key, publish


def test_shared_view_preserves_privacy_and_backend_role_rules(env):
    client, headers, service, _ = env
    with service.store.transaction() as state:
        for sid in ("A", "B"):
            state.table("student_contacts")[sid] = {"student_id": sid, "contact": f"private-{sid}"}
    task_id = publish(env)
    acceptance_id = accept(env, task_id)
    public = client.get("/api/v1/client-state")
    assert public.status_code == 200
    task = next(row for row in public.json()["data"]["tasks"] if row["task_id"] == task_id)
    assert task["active_acceptance_id"] == acceptance_id and task["pickup_detail"] == ""
    assert public.json()["data"]["acceptances"] == []
    assert "private-" not in public.text and "password_hash" not in public.text

    detail = f"/api/v1/client-state?task_id={task_id}"
    assert client.get(detail, headers=headers["C"]).json()["data"]["acceptances"] == []
    assert client.get(detail, headers=headers["A"]).json()["data"]["tasks"][0]["pickup_detail"]

    request_path = f"/api/v1/acceptances/{acceptance_id}/contact-requests"
    assert client.post(request_path, headers=key(headers["A"])).status_code == 201
    assert "private-B" not in client.get(detail, headers=headers["A"]).text
    assert client.post(request_path + "/respond", headers=key(headers["B"]), json={"decision": "APPROVE"}).status_code == 200
    allowed = client.get(detail, headers=headers["A"]).json()["data"]["contact_values"]
    assert allowed[str(task_id)] == {"student_id": "B", "contact": "private-B"}
    assert "private-B" not in client.get(detail, headers=headers["admin"]).text
    assert client.post(f"/api/v1/acceptances/{acceptance_id}/release",
                       headers=key(headers["A"]), json={"reason": "换人"}).status_code == 200
    assert "private-B" not in client.get(detail, headers=headers["A"]).text


def test_confirm_pickup_and_upload_are_atomic(env):
    from .conftest import PNG

    client, headers, _, _ = env
    task_id = publish(env)
    acceptance_id = accept(env, task_id)
    path = f"/api/v1/acceptances/{acceptance_id}/images?stage=PICKUP&confirm_pickup=true"
    request_headers = key(headers["B"])
    invalid = client.post(path, headers=request_headers, files={"file": ("bad.png", b"bad", "image/png")})
    assert invalid.status_code == 422
    details = client.get(f"/api/v1/tasks/{task_id}", headers=headers["B"]).json()["data"]
    assert details["status"] == "ACCEPTED"
    files = {"file": ("proof.png", PNG, "image/png")}
    uploaded = client.post(path, headers=request_headers, files=files)
    assert uploaded.status_code == 201
    repeated = client.post(path, headers=request_headers, files=files)
    assert repeated.json() == uploaded.json()
    details = client.get(f"/api/v1/tasks/{task_id}", headers=headers["B"]).json()["data"]
    assert details["status"] == "PICKED_UP"
