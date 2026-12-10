from .conftest import key, task_payload


API = "/api/v1"


def test_task_campus_is_persisted_filtered_and_must_match_locations(env):
    c, h, svc, clock = env
    with svc.store.transaction() as state:
        state.table("locations")[3] = {
            "location_id": 3, "name": "通州综合服务中心", "longitude": 116.7402,
            "latitude": 39.9049, "location_type": "生活服务", "description": None,
            "campus": "tongzhou", "zone": "tz0",
        }

    payload = task_payload(clock, pickup_location_id=3, delivery_location_id=3,
                           pickup_detail="综合服务中心一层", delivery_detail="综合服务中心南门",
                           campus="tongzhou")
    published = c.post(f"{API}/tasks", headers=key(h["A"]), json=payload)
    assert published.status_code == 201, published.text
    task_id = published.json()["data"]["task_id"]
    assert published.json()["data"]["campus"] == "tongzhou"

    tongzhou = c.get(f"{API}/tasks?campus=tongzhou", headers=h["A"]).json()["data"]
    zhongguancun = c.get(f"{API}/tasks?campus=zhongguancun", headers=h["A"]).json()["data"]
    assert any(row["task_id"] == task_id for row in tongzhou["items"])
    assert all(row["task_id"] != task_id for row in zhongguancun["items"])

    mismatch = c.post(f"{API}/tasks", headers=key(h["B"]), json={
        **payload, "campus": "zhongguancun",
    })
    assert mismatch.status_code == 422
    assert mismatch.json()["error"]["code"] == "CAMPUS_LOCATION_MISMATCH"
