"""对已运行的演示服务器执行完整流程；仅标准库，不打印登录令牌。"""
import argparse
import base64
from datetime import datetime, timedelta, timezone
import json
import time
import urllib.error
import urllib.request
import uuid

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aF1sAAAAASUVORK5CYII=")


def request(base, method, endpoint, payload=None, token=None, raw=None, content_type=None, idem=None):
    headers = {}
    if token:
        headers["Authorization"] = "Bearer " + token
    if idem:
        headers["Idempotency-Key"] = idem
    data = raw if raw is not None else json.dumps(payload).encode() if payload is not None else None
    if data is not None:
        headers["Content-Type"] = content_type or "application/json"
    req = urllib.request.Request(base + endpoint, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return json.load(response)["data"]
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {endpoint}: {e.code} {e.read().decode()}") from e


def main(base, dataset=False):
    publisher, acceptor, password = ("S000002", "S000003", "RucDemo!2026") if dataset else (
        "20260001", "20260002", "Demo12345!")
    pickup, delivery, reward = (62, 87, 5) if dataset else (1, 2, 20)
    a = request(base, "POST", "/auth/login", {"username": publisher, "password": password})["access_token"]
    b = request(base, "POST", "/auth/login", {"username": acceptor, "password": password})["access_token"]
    available = datetime.now(timezone.utc) + timedelta(seconds=2)
    task = request(base, "POST", "/tasks", dict(title="演示脚本：代领包裹", reward=reward,
        pickup_location_id=pickup, pickup_detail="示例取件柜", delivery_location_id=delivery, delivery_detail="示例楼下",
        available_from=available.isoformat(), deadline=(available + timedelta(hours=1)).isoformat(),
        items=[dict(name="包裹", category="快递", quantity=1)]), token=a, idem=str(uuid.uuid4()))
    tid = task["task_id"]
    acceptance = request(base, "POST", f"/tasks/{tid}/accept", token=b, idem=str(uuid.uuid4()))
    aid = acceptance["acceptance_id"]
    time.sleep(max(0, (available - datetime.now(timezone.utc)).total_seconds()) + 0.05)
    request(base, "POST", f"/acceptances/{aid}/pickup", token=b, idem=str(uuid.uuid4()))
    boundary = "campus-" + uuid.uuid4().hex
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="proof.png"\r\n'
            'Content-Type: image/png\r\n\r\n').encode() + PNG + f"\r\n--{boundary}--\r\n".encode()
    request(base, "POST", f"/acceptances/{aid}/images?stage=DELIVERY", token=b,
            raw=body, content_type=f"multipart/form-data; boundary={boundary}", idem=str(uuid.uuid4()))
    request(base, "POST", f"/acceptances/{aid}/deliver", token=b, idem=str(uuid.uuid4()))
    confirm_key = str(uuid.uuid4())
    completed = request(base, "POST", f"/acceptances/{aid}/confirm", token=a, idem=confirm_key)
    request(base, "POST", f"/acceptances/{aid}/confirm", token=a, idem=confirm_key)
    request(base, "POST", f"/acceptances/{aid}/review", {"rating": "GOOD", "content": "顺利送达"}, token=a, idem=str(uuid.uuid4()))
    print(json.dumps({"task_id": tid, "acceptance_id": aid, "status": completed["status"],
        "publisher_earnings": request(base, "GET", "/me/earnings", token=a),
        "acceptor_earnings": request(base, "GET", "/me/earnings", token=b)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000/api/v1")
    parser.add_argument("--dataset", action="store_true", help="use V3.1 dataset accounts and locations")
    args = parser.parse_args()
    main(args.base_url.rstrip("/"), args.dataset)
