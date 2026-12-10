from .conftest import PNG, accept, key, publish, task_payload


def test_edit_open_task_preserves_item_id_and_image(env):
    c, h, _, clock = env
    tid = publish(env)
    before = c.get(f"/api/v1/tasks/{tid}", headers=h["A"]).json()["data"]
    item_id = before["package"]["items"][0]["item_id"]
    uploaded = c.post(
        f"/api/v1/items/{item_id}/images",
        headers=key(h["A"]),
        files={"file": ("item.png", PNG, "image/png")},
    )
    assert uploaded.status_code == 201, uploaded.text

    payload = task_payload(
        clock,
        title="修改后的标题",
        reward=30,
        pickup_detail="新的取件位置",
        items=[
            {
                "item_id": item_id,
                "name": "修改后的包裹",
                "category": "日用品",
                "quantity": 1,
                "description": "已更新",
            }
        ],
    )
    edited = c.post(f"/api/v1/tasks/{tid}/edit", json=payload, headers=key(h["A"]))
    assert edited.status_code == 200, edited.text
    data = edited.json()["data"]
    assert data["title"] == "修改后的标题"
    assert data["reward"] == 30
    assert data["pickup_detail"] == "新的取件位置"
    assert data["package"]["items"][0]["item_id"] == item_id
    assert len(data["package"]["items"][0]["images"]) == 1


def test_edit_rejected_after_accept(env):
    c, h, _, clock = env
    tid = publish(env)
    accept(env, tid)
    response = c.post(
        f"/api/v1/tasks/{tid}/edit",
        json=task_payload(clock, title="不应保存"),
        headers=key(h["A"]),
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "TASK_NOT_EDITABLE"


def test_edit_cannot_lower_reward(env):
    c, h, _, clock = env
    tid = publish(env, reward=20)
    response = c.post(
        f"/api/v1/tasks/{tid}/edit",
        json=task_payload(clock, reward=10),
        headers=key(h["A"]),
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "REWARD_MUST_NOT_DECREASE"
