from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import secrets
import re

from .config import Settings
from .errors import BusinessError, require
from .security import Principal, hash_password, token_digest, verify_password
from .storage import Store

UTC = timezone.utc
CAMPUS_TZ = timezone(timedelta(hours=8))


def utcnow():
    return datetime.now(UTC)


class CampusService:
    def __init__(self, store: Store, settings: Settings, clock=utcnow):
        self.store, self.settings, self.clock = store, settings, clock

    def row(self, s, table, key):
        value = s.table(table).get(key)
        require(value is not None, "NOT_FOUND", "记录不存在", 404)
        return value

    def add(self, s, table, id_field, **fields):
        key = s.next_id(table)
        value = {id_field: key, **fields}
        s.table(table)[key] = value
        return value

    def assert_actor(self, s, actor, role=None):
        if role:
            require(actor.role == role, "FORBIDDEN", "当前身份无权执行此操作", 403)
        if actor.role == "student":
            student = self.row(s, "students", actor.subject)
            require(student["account_status"] == "ACTIVE", "ACCOUNT_DISABLED", "账户已停用", 403)
        else:
            self.row(s, "admins", int(actor.subject))
            self.assert_actor(s, self.student_actor(s, actor), "student")

    def student_actor(self, s, actor):
        if actor.role == "student":
            return actor
        link = self.row(s, "admin_students", int(actor.subject))
        return Principal("student", link["student_id"])

    def ensure_admin_student(self, s, admin):
        admin_id = admin["admin_id"]
        link = s.table("admin_students").get(admin_id)
        if link:
            return self.row(s, "students", link["student_id"])

        student_id = "ADM_" + secrets.token_hex(8)
        while student_id in s.table("students"):
            student_id = "ADM_" + secrets.token_hex(8)
        student = dict(student_id=student_id, name=admin["name"], password_hash="!admin-login-only",
                       registered_at=self.clock(), account_status="ACTIVE")
        s.table("students")[student_id] = student
        s.table("admin_students")[admin_id] = {"admin_id": admin_id, "student_id": student_id}
        return student

    def initialize(self):
        with self.store.transaction() as s:
            for i in range(48):
                s.table("time_slots")[i + 1] = {"slot_id": i + 1, "start_minute": i * 30}
            if self.settings.admin_username or self.settings.admin_password:
                require(bool(self.settings.admin_username) and bool(self.settings.admin_password)
                        and len(self.settings.admin_password) >= 8,
                        "INVALID_ADMIN_CONFIG", "管理员账号密码须同时设置，密码至少 8 位", 400)
                self.add(s, "admins", "admin_id", username=self.settings.admin_username,
                         name="管理员", password_hash=hash_password(self.settings.admin_password))
            elif self.settings.demo_mode:
                self.add(s, "admins", "admin_id", username="admin", name="演示管理员",
                         password_hash=hash_password("Admin12345!"))
            if not self.settings.demo_mode:
                return
            for sid, name in [("20260001", "演示同学甲"), ("20260002", "演示同学乙"),
                              ("20260003", "演示同学丙")]:
                s.table("students")[sid] = dict(student_id=sid, name=name,
                    password_hash=hash_password("Demo12345!"), registered_at=self.clock(), account_status="ACTIVE")
                s.table("student_contacts")[sid] = {"student_id": sid, "contact": f"campus-demo-{sid}"}
            for name, lon, lat, kind, aliases in [
                ("示例快递站", 116.3100, 39.9700, "PICKUP", ["快递站", "驿站"]),
                ("示例宿舍一", 116.3110, 39.9710, "DORM", ["一号宿舍"]),
                ("示例教学楼", 116.3120, 39.9720, "TEACHING", ["教学楼"])]:
                loc = self.add(s, "locations", "location_id", name=name, longitude=lon,
                               latitude=lat, location_type=kind, description="虚构联调数据，非实测地点")
                for alias in aliases:
                    s.table("location_aliases")[(loc["location_id"], alias)] = {
                        "location_id": loc["location_id"], "alias": alias}
            self._publish(s, Principal("student", "20260001"), dict(
                title="演示：代领两个包裹", description="可用来联调完整任务流程", reward=20,
                pickup_location_id=1, pickup_detail="示例取件柜 A01", delivery_location_id=2,
                delivery_detail="示例宿舍楼下", available_from=self.clock() + timedelta(minutes=5),
                deadline=self.clock() + timedelta(hours=4), package_name=None, package_description=None,
                pickup_windows=[], items=[dict(name="包裹", category="快递", quantity=2,
                    description=None, precautions="易碎", location_detail=None)]))

    def register(self, data):
        with self.store.transaction() as s:
            require(data.student_id not in s.table("students"), "STUDENT_EXISTS", "学号已注册")
            value = dict(student_id=data.student_id, name=data.name,
                         password_hash=hash_password(data.password), registered_at=self.clock(), account_status="ACTIVE")
            s.table("students")[data.student_id] = value
            s.table("student_contacts")[data.student_id] = {"student_id": data.student_id, "contact": data.contact}
            return self.public_student(value)

    def login(self, data):
        with self.store.transaction() as s:
            if data.role == "student":
                user = s.table("students").get(data.username)
                subject = data.username
            else:
                user = next((a for a in s.table("admins").values() if a["username"] == data.username), None)
                subject = str(user["admin_id"]) if user else ""
            require(user is not None and verify_password(data.password, user["password_hash"]),
                    "INVALID_CREDENTIALS", "账号或密码错误", 401)
            actor = Principal(data.role, subject)
            if actor.role == "admin":
                student = self.ensure_admin_student(s, user)
                profile = {**self.public_student(student), "admin_id": user["admin_id"], "username": user["username"]}
            else:
                profile = self.public_student(user)
            self.assert_actor(s, actor)
            token = secrets.token_urlsafe(32)
            expiry = self.clock() + timedelta(hours=self.settings.token_hours)
            s.sessions[token_digest(token)] = {"role": actor.role, "subject": actor.subject, "expires_at": expiry}
            return {"access_token": token, "token_type": "bearer", "expires_at": expiry,
                    "user": profile}

    def authenticate(self, token):
        with self.store.transaction(write=False) as s:
            session = s.sessions.get(token_digest(token))
            require(session is not None and session["expires_at"] > self.clock(),
                    "UNAUTHENTICATED", "请登录或重新登录", 401)
            actor = Principal(session["role"], session["subject"])
            self.assert_actor(s, actor)
            return actor

    def logout(self, token):
        with self.store.transaction() as s:
            s.sessions.pop(token_digest(token), None)
        return {"logged_out": True}

    @staticmethod
    def public_student(value):
        return {field: value[field] for field in ("student_id", "name", "registered_at", "account_status")}

    def credit_score(self, s, student_id):
        return 100 + sum(row["score_change"] for row in s.find("credit_ledger", student_id=student_id))

    def total_earned(self, s, student_id):
        total = 0
        for record in s.find("acceptances", acceptor_id=student_id, end_type="COMPLETED"):
            task = self.row(s, "tasks", record["task_id"])
            if task["status"] == "COMPLETED":
                total += task["reward"]
        return total

    def notify(self, s, sid, kind, title, body, task_id=None, *, appeal_id=None, delta=None, reminder_key=None):
        self.add(s, "notifications", "notification_id", student_id=sid, kind=kind, title=title, body=body,
                 task_id=task_id, appeal_id=appeal_id, score_change=delta, reminder_key=reminder_key,
                 created_at=self.clock(), read_at=None)

    def _read_notifications(self, s, actor, data, notification_id=None):
        if notification_id is None:
            rows = s.find("notifications", student_id=actor.subject, read_at=None)
        else:
            row = s.table("notifications").get(notification_id)
            require(row is not None and row["student_id"] == actor.subject, "NOT_FOUND", "消息不存在", 404)
            rows = [row] if row["read_at"] is None else []
        now = self.clock()
        for row in rows:
            row["read_at"] = now
        return {"marked": len(rows)}

    def credit(self, s, sid, delta, source, source_id, event=None, *, task_id):
        if delta == 0:
            return
        field = {"acceptance_credit": "acceptance_id", "review_credit": "review_id"}[source]
        require(not any(source != "acceptance_credit" or x["event_type"] == event
                        for x in s.find(source, **{field: source_id})), "DUPLICATE_CREDIT", "该事件已经计分")
        ledger = self.add(s, "credit_ledger", "credit_ledger_id", student_id=sid, score_change=delta,
                          reason=event or source, created_at=self.clock())
        key = ledger["credit_ledger_id"]
        s.table(source)[key] = {"credit_ledger_id": key, field: source_id}
        if source == "acceptance_credit":
            s.table(source)[key]["event_type"] = event
        self.notify(s, sid, "CREDIT_CHANGED", "信誉分变动", f"本次订单信誉分变动 {delta:+d} 分。", task_id, delta=delta)

    def record_adjustment(self, s, admin_id, sid, delta, reason, *, appeal=None, original_id=None):
        ledger = self.add(s, "credit_ledger", "credit_ledger_id", student_id=sid, score_change=delta,
                          reason="APPEAL_REFUND" if appeal else "ADMIN_ADJUST", created_at=self.clock())
        lid = ledger["credit_ledger_id"]
        appeal_id = appeal["appeal_id"] if appeal else None
        s.table("credit_adjustments")[lid] = {"credit_ledger_id": lid, "admin_id": admin_id, "reason": reason,
                                             "appeal_id": appeal_id, "original_ledger_id": original_id}
        self.notify(s, sid, "CREDIT_CHANGED", "信誉分变动", f"信誉分 {delta:+d} 分。{reason}"[:500],
                    appeal["task_id"] if appeal else None, appeal_id=appeal_id, delta=delta)
        return ledger

    def _adjust_credit(self, s, actor, data, resource_id=None):
        student = self.row(s, "students", data["student_id"])
        require(student["account_status"] == "ACTIVE", "ACCOUNT_DISABLED", "账户已停用")
        require(data["delta"] != 0, "INVALID_ADJUSTMENT", "调整分值不能为零", 422)
        return self.record_adjustment(s, int(actor.subject), student["student_id"], data["delta"], data["reason"])

    def _broadcast_system_message(self, s, actor, data, resource_id=None):
        recipients = sorted((student for student in s.table("students").values()
                             if student["account_status"] == "ACTIVE"),
                            key=lambda student: student["student_id"])
        for student in recipients:
            self.notify(s, student["student_id"], "SYSTEM", data["title"], data["body"])
        return {"sent_to": len(recipients), "title": data["title"], "body": data["body"]}

    def refund_order_deductions(self, s, appeal, admin_id):
        sid = appeal["appellant_id"]
        deduction_ids = set()
        for acceptance in s.find("acceptances", task_id=appeal["task_id"]):
            aid = acceptance["acceptance_id"]
            for source in s.find("acceptance_credit", acceptance_id=aid):
                deduction_ids.add(source["credit_ledger_id"])
            for review in s.find("reviews", acceptance_id=aid):
                for source in s.find("review_credit", review_id=review["review_id"]):
                    deduction_ids.add(source["credit_ledger_id"])
        restored = 0
        for lid in sorted(deduction_ids):
            original = self.row(s, "credit_ledger", lid)
            if (original["student_id"] != sid or original["score_change"] >= 0
                    or original["created_at"] > appeal["created_at"]
                    or s.find("credit_adjustments", original_ledger_id=lid)):
                continue
            delta = -original["score_change"]
            self.record_adjustment(s, admin_id, sid, delta, "订单申诉成立，恢复原扣分", appeal=appeal, original_id=lid)
            restored += delta
        return restored

    def execute(self, actor, operation, payload, key, resource_id=None):
        """所有受保护写操作在同一原子边界校验幂等、执行业务、保存结果。"""
        operations = {
            "publish": self._publish, "edit_task": self._edit_task, "accept": self._accept, "pickup": self._pickup,
            "deliver": self._deliver, "confirm": self._confirm, "withdraw": self._withdraw,
            "cancel": self._cancel, "release": self._release, "reward": self._reward, "review": self._review,
            "update_contact": self._update_contact, "close_account": self._close_account,
            "request_contact": self._request_contact, "respond_to_contact": self._respond_to_contact,
            "appeal": self._appeal, "decide": self._decide, "adjust_credit": self._adjust_credit,
            "broadcast_system_message": self._broadcast_system_message,
            "read_notifications": self._read_notifications,
            "image": self._image, "pickup_evidence": self._pickup_evidence,
        }
        encoded = json.dumps({"op": operation, "resource": resource_id, "data": payload},
            sort_keys=True, ensure_ascii=False, default=lambda x:
            hashlib.sha256(x).hexdigest() if isinstance(x, bytes) else str(x))
        fingerprint = hashlib.sha256(encoded.encode()).hexdigest()
        with self.store.transaction() as s:
            admin_operation = operation in {"decide", "adjust_credit", "broadcast_system_message"}
            self.assert_actor(s, actor, "admin" if admin_operation else None)
            if not admin_operation:
                actor = self.student_actor(s, actor)
            scope = (actor.role, actor.subject, key)
            previous = s.idempotency.get(scope)
            if previous:
                require(previous["fingerprint"] == fingerprint, "IDEMPOTENCY_KEY_REUSED",
                        "同一幂等键已用于不同请求，请为新操作生成新键")
                return deepcopy(previous["result"]), True
            result = operations[operation](s, actor, payload, resource_id)
            s.idempotency[scope] = {"fingerprint": fingerprint, "result": deepcopy(result)}
            return deepcopy(result), False

    def _publish(self, s, actor, data, resource_id=None):
        now = self.clock()
        data = {**data, "available_from": data["available_from"] or now}
        require(data["available_from"] >= now and data["deadline"] > data["available_from"],
                "INVALID_TASK_TIME", "需满足发布时间 ≤ 最早领取时间 < 截止时间", 422)
        campus = data.get("campus") or "zhongguancun"
        for field in ["pickup_location_id", "delivery_location_id"]:
            location = self.row(s, "locations", data[field])
            require((location.get("campus") or "zhongguancun") == campus,
                    "CAMPUS_LOCATION_MISMATCH", "取送地点必须属于当前选择的校区", 422)
        windows = []
        for window in data["pickup_windows"]:
            day = window["date"]
            if isinstance(day, str):
                day = datetime.fromisoformat(day).date()
            start = datetime.combine(day, datetime.min.time(), CAMPUS_TZ) + timedelta(minutes=window["start_minute"])
            require(data["available_from"] <= start and start + timedelta(minutes=30) <= data["deadline"],
                    "INVALID_PICKUP_WINDOW", "领取时间片必须完整位于任务允许时间内", 422)
            windows.append((day, window["start_minute"] // 30 + 1))
        require(len(windows) == len(set(windows)), "DUPLICATE_PICKUP_WINDOW", "时间片不能重复", 422)
        task = self.add(s, "tasks", "task_id", publisher_id=actor.subject,
            **{k: data[k] for k in ["campus", "title", "description", "reward", "pickup_location_id", "pickup_detail",
                 "delivery_location_id", "delivery_detail", "available_from", "deadline"]},
            published_at=now, status="OPEN", canceled_at=None, cancel_reason=None)
        tid = task["task_id"]
        package = self.add(s, "packages", "package_id", task_id=tid,
                          package_name=data["package_name"], description=data["package_description"])
        for item in data["items"]:
            values = {key: value for key, value in item.items() if key != "item_id"}
            self.add(s, "items", "item_id", package_id=package["package_id"], **values)
        for day, slot in windows:
            s.table("task_time_slots")[(tid, day, slot)] = {"task_id": tid, "date": day, "slot_id": slot}
        return self.task_view(s, task, actor)

    def _edit_task(self, s, actor, data, task_id):
        task = self.row(s, "tasks", task_id)
        require(task["publisher_id"] == actor.subject, "FORBIDDEN", "只有发布者可以修改委托", 403)
        require(task["status"] == "OPEN" and task["deadline"] > self.clock(),
                "TASK_NOT_EDITABLE", "只有尚未接单且未过期的委托可以修改", 409)
        require(self.active_acceptance(s, task_id) is None,
                "TASK_NOT_EDITABLE", "该委托已经被接单，无法修改", 409)

        reward = data.get("reward", task["reward"])
        require(reward >= task["reward"], "REWARD_MUST_NOT_DECREASE",
                "修改委托不能降低报酬", 422)
        available_from = data.get("available_from", task["available_from"]) or task["available_from"]
        deadline = data.get("deadline", task["deadline"])
        require(deadline > self.clock() and available_from < deadline,
                "INVALID_TASK_TIME", "需满足最早领取时间早于截止时间，且截止时间仍在未来", 422)

        pickup_location_id = data.get("pickup_location_id", task["pickup_location_id"])
        delivery_location_id = data.get("delivery_location_id", task["delivery_location_id"])
        campus = data.get("campus", task.get("campus") or "zhongguancun")
        for field, location_id in (("pickup_location_id", pickup_location_id),
                                   ("delivery_location_id", delivery_location_id)):
            location = self.row(s, "locations", location_id)
            require((location.get("campus") or "zhongguancun") == campus,
                    "CAMPUS_LOCATION_MISMATCH", "取送地点必须属于当前选择的校区", 422)

        for field in ("campus", "title", "description", "pickup_location_id", "pickup_detail",
                      "delivery_location_id", "delivery_detail", "available_from", "deadline"):
            if field in data:
                task[field] = data[field]
        task["campus"] = campus
        task["reward"] = reward
        task["available_from"] = available_from
        task["deadline"] = deadline

        package = s.find("packages", task_id=task_id)[0]
        if "package_name" in data:
            package["package_name"] = data["package_name"]
        if "package_description" in data:
            package["description"] = data["package_description"]

        if "pickup_windows" in data:
            windows = []
            for window in data["pickup_windows"]:
                day = window["date"]
                if isinstance(day, str):
                    day = datetime.fromisoformat(day).date()
                start = datetime.combine(day, datetime.min.time(), CAMPUS_TZ) + timedelta(minutes=window["start_minute"])
                require(available_from <= start and start + timedelta(minutes=30) <= deadline,
                        "INVALID_PICKUP_WINDOW", "领取时间片必须完整位于任务允许时间内", 422)
                windows.append((day, window["start_minute"] // 30 + 1))
            require(len(windows) == len(set(windows)), "DUPLICATE_PICKUP_WINDOW", "时间片不能重复", 422)
            for row in s.find("task_time_slots", task_id=task_id):
                s.table("task_time_slots").pop((task_id, row["date"], row["slot_id"]))
            for day, slot in windows:
                s.table("task_time_slots")[(task_id, day, slot)] = {
                    "task_id": task_id, "date": day, "slot_id": slot,
                }

        if "items" in data:
            existing = sorted(s.find("items", package_id=package["package_id"]),
                              key=lambda item: item["item_id"])
            existing_by_id = {item["item_id"]: item for item in existing}
            kept_ids = set()
            for item in data["items"]:
                item_id = item.get("item_id")
                values = {key: value for key, value in item.items() if key != "item_id"}
                values["package_id"] = package["package_id"]
                if item_id is not None:
                    require(item_id in existing_by_id, "INVALID_ITEM_ID",
                            "物品不属于当前委托，请刷新后重试", 409)
                    existing_by_id[item_id].update(values)
                    kept_ids.add(item_id)
                else:
                    self.add(s, "items", "item_id", **values)
            for item in existing:
                if item["item_id"] in kept_ids:
                    continue
                for image in s.find("images", item_id=item["item_id"]):
                    s.blobs.pop(image["image_id"], None)
                    s.table("images").pop(image["image_id"], None)
                s.table("items").pop(item["item_id"])

        return self.task_view(s, task, actor)

    def active_acceptance(self, s, task_id):
        return next(iter(s.find("acceptances", task_id=task_id, ended_at=None)), None)

    def owned_acceptance(self, s, actor, acceptance_id, role):
        a = self.row(s, "acceptances", acceptance_id)
        t = self.row(s, "tasks", a["task_id"])
        owner = a["acceptor_id"] if role == "acceptor" else t["publisher_id"]
        require(owner == actor.subject, "FORBIDDEN", "无权操作这条接单记录", 403)
        return a, t

    def _accept(self, s, actor, data, task_id):
        t = self.row(s, "tasks", task_id)
        require(actor.subject != t["publisher_id"], "SELF_ACCEPT_FORBIDDEN", "不能接自己发布的任务", 403)
        require(t["status"] == "OPEN" and t["deadline"] > self.clock(), "TASK_UNAVAILABLE", "任务已被接走或已失效")
        require(self.active_acceptance(s, task_id) is None, "TASK_UNAVAILABLE", "任务已有有效接单")
        a = self.add(s, "acceptances", "acceptance_id", task_id=task_id, acceptor_id=actor.subject,
            accepted_at=self.clock(), picked_up_at=None, acceptor_confirmed_at=None,
            publisher_confirmed_at=None, ended_at=None, end_type=None, end_reason=None)
        t["status"] = "ACCEPTED"
        self.notify(s, t["publisher_id"], "TASK_ACCEPTED", "委托已被接单", "有人接了你发布的委托。", task_id)
        self.notify(s, actor.subject, "TASK_ACCEPTED_SELF", "接单成功", "你已接下这笔委托。", task_id)
        return a

    def _pickup(self, s, actor, data, acceptance_id):
        a, t = self.owned_acceptance(s, actor, acceptance_id, "acceptor")
        if a["picked_up_at"] is not None and a["end_type"] in {None, "COMPLETED"}:
            return a
        require(a["ended_at"] is None and t["status"] == "ACCEPTED", "INVALID_TASK_STATE", "当前状态无法领取")
        now = self.clock()
        require(t["available_from"] <= now < t["deadline"], "OUTSIDE_PICKUP_TIME", "不在允许的领取时间内")
        windows = s.find("task_time_slots", task_id=t["task_id"])
        if windows:
            local = now.astimezone(CAMPUS_TZ)
            minute = local.hour * 60 + local.minute
            require(any(w["date"] == local.date() and
                        (w["slot_id"] - 1) * 30 <= minute < w["slot_id"] * 30 for w in windows),
                    "OUTSIDE_PICKUP_WINDOW", "当前不在选定的 30 分钟领取窗口内")
        a["picked_up_at"], t["status"] = now, "PICKED_UP"
        self.notify(s, t["publisher_id"], "ORDER_EVENT", "已确认取物", "接单人已确认取物。", t["task_id"])
        return a

    def _deliver(self, s, actor, data, acceptance_id):
        a, t = self.owned_acceptance(s, actor, acceptance_id, "acceptor")
        if a["acceptor_confirmed_at"] and a["end_type"] in {None, "COMPLETED"}:
            return a
        require(a["ended_at"] is None and t["status"] == "PICKED_UP", "INVALID_TASK_STATE", "请先确认领取物品")
        require(bool(s.find("images", acceptance_id=acceptance_id, evidence_stage="DELIVERY")),
                "DELIVERY_EVIDENCE_REQUIRED", "请先上传送达凭证")
        a["acceptor_confirmed_at"], t["status"] = self.clock(), "CONFIRMING"
        self.notify(s, t["publisher_id"], "ORDER_EVENT", "请确认收货", "接单人已确认送达。", t["task_id"])
        return a

    def _confirm(self, s, actor, data, acceptance_id):
        a, t = self.owned_acceptance(s, actor, acceptance_id, "publisher")
        if a["end_type"] == "COMPLETED":
            return self.task_view(s, t, actor)
        require(a["ended_at"] is None and a["acceptor_confirmed_at"] is not None
                and t["status"] == "CONFIRMING", "INVALID_TASK_STATE", "接单者尚未确认送达")
        a["publisher_confirmed_at"] = self.clock()
        a.update(ended_at=self.clock(), end_type="COMPLETED")
        t["status"] = "COMPLETED"
        self.credit(s, a["acceptor_id"], 2, "acceptance_credit", acceptance_id, "COMPLETED", task_id=t["task_id"])
        for sid in (a["acceptor_id"], t["publisher_id"]):
            self.notify(s, sid, "TASK_COMPLETED", "订单已完成", "发布人已确认收货。", t["task_id"])
        return self.task_view(s, t, actor)

    def _withdraw(self, s, actor, data, acceptance_id):
        a, t = self.owned_acceptance(s, actor, acceptance_id, "acceptor")
        if a["end_type"] == "AGENT_WITHDRAW":
            return a
        require(a["ended_at"] is None and a["picked_up_at"] is None, "MANUAL_HANDLING_REQUIRED",
                "当前接单已结束或已领取，无法退出")
        if self.clock() >= t["deadline"]:
            self.expire_task(s, t, a)
        else:
            a.update(ended_at=self.clock(), end_type="AGENT_WITHDRAW", end_reason=data["reason"])
            t["status"] = "OPEN"
            self.credit(s, actor.subject, -5, "acceptance_credit", acceptance_id, "AGENT_WITHDRAW", task_id=t["task_id"])
            self.notify(s, t["publisher_id"], "ACCEPTANCE_RELEASED", "接单人已退出", "委托已重新开放接单。", t["task_id"])
        return a

    def _release(self, s, actor, data, acceptance_id):
        a, t = self.owned_acceptance(s, actor, acceptance_id, "publisher")
        if a["end_type"] == "PUBLISHER_RELEASE":
            return a
        require(a["ended_at"] is None and a["picked_up_at"] is None and t["status"] == "ACCEPTED",
                "INVALID_TASK_STATE", "只能撤销尚未领取的当前接单")
        now = self.clock()
        require(t["deadline"] > now, "TASK_UNAVAILABLE", "任务已到期，无法重新开放")
        a.update(ended_at=now, end_type="PUBLISHER_RELEASE", end_reason=data["reason"])
        t["status"] = "OPEN"
        self.notify(s, a["acceptor_id"], "ACCEPTANCE_RELEASED", "接单已撤销", "发布人已撤销本次接单。", t["task_id"])
        return a

    def _cancel(self, s, actor, data, task_id):
        t = self.row(s, "tasks", task_id)
        require(t["publisher_id"] == actor.subject, "FORBIDDEN", "只有发布者可以取消任务", 403)
        if t["status"] == "CANCELED":
            return self.task_view(s, t, actor)
        require(t["status"] in {"OPEN", "ACCEPTED"}, "MANUAL_HANDLING_REQUIRED", "只有待接单或已接单尚未领取的委托可以取消")
        a = self.active_acceptance(s, task_id)
        if self.clock() >= t["deadline"]:
            self.expire_task(s, t, a)
            return self.task_view(s, t, actor)
        t.update(status="CANCELED", canceled_at=self.clock(), cancel_reason=data["reason"])
        if a:
            a.update(ended_at=self.clock(), end_type="PUBLISHER_CANCEL", end_reason=data["reason"])
            self.credit(s, actor.subject, -5, "acceptance_credit", a["acceptance_id"], "PUBLISHER_CANCEL", task_id=task_id)
            self.notify(s, a["acceptor_id"], "TASK_CANCELLED", "委托已取消", "发布人已取消委托。", task_id)
        return self.task_view(s, t, actor)

    @staticmethod
    def acceptance_is_current(task, acceptance, now):
        return acceptance is not None and acceptance["ended_at"] is None and (
            task["status"] in {"PICKED_UP", "CONFIRMING"}
            or (task["status"] == "ACCEPTED" and now < task["deadline"])
        )

    def _update_contact(self, s, actor, data, resource_id=None):
        contacts = s.table("student_contacts")
        current = contacts.get(actor.subject)
        if current is None:
            contacts[actor.subject] = {"student_id": actor.subject, "contact": data["contact"]}
        else:
            current["contact"] = data["contact"]
        return {"updated": True}

    def close_state(self, s, sid):
        published = s.find("tasks", publisher_id=sid)
        unfinished = {"OPEN", "ACCEPTED", "PICKED_UP", "CONFIRMING"}
        running = sum(task["status"] in unfinished for task in published) + len(s.find("acceptances", acceptor_id=sid, ended_at=None))
        appeals = len(s.find("appeals", appellant_id=sid, status="PENDING"))
        blockers = []
        if running:
            blockers.append({"code": "ACCOUNT_HAS_ACTIVE_ORDERS", "reason": "请先完成或取消进行中的委托"})
        if appeals:
            blockers.append({"code": "ACCOUNT_HAS_PENDING_APPEALS", "reason": "请等待申诉处理完成后再注销"})
        # Only an active acceptance can have an actionable contact request; it is already counted above.
        return {"canClose": not blockers, "runningTasks": running, "pendingAppeals": appeals, "blockers": blockers}

    def _close_account(self, s, actor, data, resource_id=None):
        sid = actor.subject
        blockers = self.close_state(s, sid)["blockers"]
        if blockers:
            raise BusinessError(blockers[0]["code"], blockers[0]["reason"])
        student = self.row(s, "students", sid)
        student.update(name="已注销用户", password_hash="!closed", account_status="SUSPENDED")
        s.table("student_contacts").pop(sid, None)
        s.revoke_sessions("student", sid)
        for link in s.find("admin_students", student_id=sid):
            admin = self.row(s, "admins", link["admin_id"])
            admin.update(name="已注销用户", password_hash="!closed")
            s.revoke_sessions("admin", str(link["admin_id"]))
        for task in s.find("tasks", publisher_id=sid):
            for acceptance in s.find("acceptances", task_id=task["task_id"]):
                for review in s.find("reviews", acceptance_id=acceptance["acceptance_id"]):
                    review["content"] = None
        for appeal in s.find("appeals", appellant_id=sid):
            appeal["evidence"] = None
        return {"closed": True}

    def contact_parties(self, s, actor, acceptance_id):
        acceptance = self.row(s, "acceptances", acceptance_id)
        task = self.row(s, "tasks", acceptance["task_id"])
        publisher, acceptor = task["publisher_id"], acceptance["acceptor_id"]
        require(actor.role == "student" and actor.subject in (publisher, acceptor),
                "FORBIDDEN", "只有本次接单双方可以申请或查看联系方式", 403)
        other = acceptor if actor.subject == publisher else publisher
        return other, self.acceptance_is_current(task, acceptance, self.clock())

    def acceptance_contact(self, s, actor, acceptance_id):
        other, active = self.contact_parties(s, actor, acceptance_id)
        requests = s.table("contact_requests")
        outgoing = requests.get((acceptance_id, actor.subject))
        incoming = requests.get((acceptance_id, other))
        contact = s.table("student_contacts").get(other) if active else None
        approved = outgoing is not None and outgoing["status"] == "APPROVED"
        return {"contact": contact["contact"] if contact and approved else None,
                "outgoing": outgoing, "incoming": incoming,
                "can_request": contact is not None and (outgoing is None or outgoing["status"] == "REJECTED"),
                "can_respond": active and incoming is not None and incoming["status"] == "PENDING"}

    def _request_contact(self, s, actor, data, acceptance_id):
        other, active = self.contact_parties(s, actor, acceptance_id)
        require(active, "INVALID_TASK_STATE", "本次接单已结束，无法申请联系方式")
        key = (acceptance_id, actor.subject)
        requests = s.table("contact_requests")
        existing = requests.get(key)
        if existing is not None and existing["status"] != "REJECTED":
            return existing
        require(s.table("student_contacts").get(other) is not None,
                "CONTACT_UNAVAILABLE", "对方暂未填写联系方式")
        request = {"acceptance_id": acceptance_id, "requester_id": actor.subject,
                   "status": "PENDING", "requested_at": self.clock(), "responded_at": None}
        requests[key] = request
        task_id = self.row(s, "acceptances", acceptance_id)["task_id"]
        self.notify(s, other, "CONTACT_REQUEST", "收到联系方式申请", "请在订单中同意或拒绝这次申请。", task_id)
        return request

    def _respond_to_contact(self, s, actor, data, acceptance_id):
        other, active = self.contact_parties(s, actor, acceptance_id)
        require(active, "INVALID_TASK_STATE", "本次接单已结束，无法处理联系方式申请")
        request = self.row(s, "contact_requests", (acceptance_id, other))
        status = {"APPROVE": "APPROVED", "REJECT": "REJECTED"}[data["decision"]]
        if request["status"] == status:
            return request
        require(request["status"] == "PENDING", "CONTACT_REQUEST_RESOLVED", "该申请已经处理")
        request.update(status=status, responded_at=self.clock())
        task_id = self.row(s, "acceptances", acceptance_id)["task_id"]
        self.notify(s, other, "CONTACT_" + status, "联系方式申请已处理",
                    "对方已同意你的申请。" if status == "APPROVED" else "对方已拒绝你的申请。", task_id)
        return request

    def _reward(self, s, actor, data, task_id):
        t = self.row(s, "tasks", task_id)
        require(t["publisher_id"] == actor.subject, "FORBIDDEN", "只有发布者可以追加报酬", 403)
        require(t["status"] == "OPEN" and t["deadline"] > self.clock(), "INVALID_TASK_STATE", "仅有效待接单任务可追加报酬")
        delta = data["reward"] - t["reward"]
        require(delta > 0, "REWARD_MUST_INCREASE", "新报酬必须高于当前报酬", 422)
        t["reward"] = data["reward"]
        return self.task_view(s, t, actor)

    def _review(self, s, actor, data, acceptance_id):
        a, _ = self.owned_acceptance(s, actor, acceptance_id, "publisher")
        require(a["end_type"] == "COMPLETED", "TASK_NOT_COMPLETED", "只能评价成功完成的接单")
        require(not s.find("reviews", acceptance_id=acceptance_id),
                "REVIEW_EXISTS", "该接单已经评价")
        r = self.add(s, "reviews", "review_id", acceptance_id=acceptance_id, rating=data["rating"],
                     content=data["content"], created_at=self.clock(), status="ACTIVE")
        self.credit(s, a["acceptor_id"], {"GOOD": 1, "NEUTRAL": 0, "BAD": -3}[data["rating"]],
                    "review_credit", r["review_id"], task_id=a["task_id"])
        self.notify(s, a["acceptor_id"], "REVIEW_RECEIVED", "收到订单评价", "发布人已评价这笔订单。", a["task_id"])
        return r

    def expire_task(self, s, t, a):
        t["status"] = "EXPIRED"
        self.notify(s, t["publisher_id"], "TASK_TIMEOUT", "委托已到期", "到期前未取物，委托已结束。", t["task_id"])
        if a:
            a.update(ended_at=self.clock(), end_type="TIMEOUT", end_reason="截止前未领取，任务自动结束")
            self.notify(s, a["acceptor_id"], "TASK_TIMEOUT", "接单已到期", "到期前未取物，本次接单已结束。", t["task_id"])

    def expire_due_tasks(self):
        with self.store.transaction() as s:
            return self.expire_due_tasks_in_transaction(s)

    def expire_due_tasks_in_transaction(self, s):
        now = self.clock()
        ids = []
        for status in ("OPEN", "ACCEPTED"):
            for task in s.find("tasks", status=status):
                if task["deadline"] <= now:
                    task_id = task["task_id"]
                    self.expire_task(s, task, self.active_acceptance(s, task_id))
                    ids.append(task_id)
                elif task["deadline"] <= now + timedelta(minutes=30):
                    active = self.active_acceptance(s, task["task_id"])
                    recipients = [task["publisher_id"]] + ([active["acceptor_id"]] if active else [])
                    reminder = f"pickup:{task['task_id']}:{task['deadline'].isoformat()}"
                    for sid in recipients:
                        if not s.find("notifications", student_id=sid, reminder_key=reminder):
                            self.notify(s, sid, "DEADLINE_NEAR", "委托即将截止", "距离截止不足半小时，请留意取物进度。",
                                        task["task_id"], reminder_key=reminder)
        return {"expired_task_ids": ids, "count": len(ids)}

    def _pickup_evidence(self, s, actor, data, acceptance_id):
        self._pickup(s, actor, {}, acceptance_id)
        return self._image(s, actor, data, acceptance_id)

    def _image(self, s, actor, data, resource_id):
        item_id, acceptance_id = data.get("item_id"), data.get("acceptance_id")
        if item_id is not None:
            item = self.row(s, "items", item_id)
            package = self.row(s, "packages", item["package_id"])
            task = self.row(s, "tasks", package["task_id"])
            require(task["publisher_id"] == actor.subject, "FORBIDDEN", "只有发布者可以上传物品图片", 403)
            require(task["status"] == "OPEN", "INVALID_TASK_STATE", "接单后不能修改物品图片")
        else:
            a, task = self.owned_acceptance(s, actor, acceptance_id, "acceptor")
            require(a["ended_at"] is None and a["picked_up_at"] is not None and
                    a["acceptor_confirmed_at"] is None, "INVALID_TASK_STATE", "凭证须在领取后、确认送达前上传")
        content = data["content"]
        mime = ("image/png" if content.startswith(b"\x89PNG\r\n\x1a\n") else
                "image/jpeg" if content.startswith(b"\xff\xd8\xff") else
                "image/webp" if content.startswith(b"RIFF") and content[8:12] == b"WEBP" else None)
        require(mime is not None, "INVALID_IMAGE", "只接受 PNG、JPEG、WebP 图片", 422)
        require(0 < len(content) <= 5 * 1024 * 1024, "IMAGE_TOO_LARGE", "图片不能超过 5 MB", 413)
        image = self.add(s, "images", "image_id", item_id=item_id, acceptance_id=acceptance_id,
                         evidence_stage=data.get("evidence_stage"), file_path="", caption=data.get("caption"),
                         uploaded_at=self.clock(), sort_order=0)
        image["file_path"] = f"/api/v1/images/{image['image_id']}/content"
        s.blobs[image["image_id"]] = content
        if acceptance_id is not None:
            stage = "取物" if data["evidence_stage"] == "PICKUP" else "送达"
            self.notify(s, task["publisher_id"], "EVIDENCE_UPLOADED", "收到交接凭证", f"接单人已上传{stage}凭证。", task["task_id"])
        return {**image, "content_type": mime}

    def order_participant(self, s, task_id, student_id):
        task = self.row(s, "tasks", task_id)
        return task["publisher_id"] == student_id or bool(
            s.find("acceptances", task_id=task_id, acceptor_id=student_id))

    def _appeal(self, s, actor, data, resource_id=None):
        task_id = data["task_id"]
        require(self.order_participant(s, task_id, actor.subject),
                "FORBIDDEN", "只能对自己发布或接过的订单申诉", 403)
        require(not s.find("appeals", appellant_id=actor.subject, task_id=task_id, status="PENDING"),
                "APPEAL_EXISTS", "这笔订单已有待处理的申诉")
        return self.add(s, "appeals", "appeal_id", appellant_id=actor.subject, **data,
                        created_at=self.clock(), status="PENDING", reviewer_id=None,
                        resolution=None, reviewed_at=None)

    def _decide(self, s, actor, data, appeal_id):
        appeal = self.row(s, "appeals", appeal_id)
        student_id = self.student_actor(s, actor).subject
        require(not self.order_participant(s, appeal["task_id"], student_id),
                "FORBIDDEN", "不能处理自己发布或接过的订单申诉", 403)
        require(appeal["status"] == "PENDING", "APPEAL_ALREADY_REVIEWED", "该申诉已审核")
        status = {"APPROVE": "APPROVED", "REJECT": "REJECTED"}[data["decision"]]
        appeal.update(status=status, reviewer_id=int(actor.subject),
                      resolution=data["resolution"], reviewed_at=self.clock())
        if status == "APPROVED":
            restored = self.refund_order_deductions(s, appeal, int(actor.subject))
            result = f"申诉成立，本次恢复 {restored} 分。" if restored else "申诉成立，本次没有可退回的订单扣分。"
            if appeal["resolution"] == "申诉成立：恢复被扣信誉分。":
                appeal["resolution"] = result
        else:
            result = "申诉已驳回，请查看处理结论。"
        self.notify(s, appeal["appellant_id"], "APPEAL_DECIDED", "申诉已有结论", result,
                    appeal["task_id"], appeal_id=appeal_id)
        return appeal

    def task_view(self, s, task, actor):
        tid = task["task_id"]
        package = s.find("packages", task_id=tid)[0]
        active = self.active_acceptance(s, tid)
        now = self.clock()
        can_view_handoff = actor.subject == task["publisher_id"] or (
            self.acceptance_is_current(task, active, now) and actor.subject == active["acceptor_id"]
        )
        items = [{**i, "location_detail": i["location_detail"] if can_view_handoff else None,
                  "images": [self.image_view(im) for im in s.find("images", item_id=i["item_id"])]}
                 for i in s.find("items", package_id=package["package_id"])]
        expiry_reason = None
        if task["status"] == "EXPIRED":
            timed_out_acceptance = s.find("acceptances", task_id=tid, end_type="TIMEOUT")
            expiry_reason = "ACCEPTED_NOT_PICKED_UP" if timed_out_acceptance else "UNACCEPTED"
        return {**task, "campus": task.get("campus") or "zhongguancun",
                "is_overdue": task["deadline"] <= now and task["status"] not in {"COMPLETED", "CANCELED", "EXPIRED"},
                "expiry_reason": expiry_reason,
                "pickup_detail": task["pickup_detail"] if can_view_handoff else "",
                "delivery_detail": task["delivery_detail"] if can_view_handoff else "",
                "package": {**package, "items": items},
                "active_acceptance_id": active["acceptance_id"] if active else None,
                "pickup_windows": s.find("task_time_slots", task_id=tid)}

    def query(self, actor, name, **params):
        with self.store.transaction(write=False) as s:
            self.assert_actor(s, actor, "admin" if name == "admin_appeals" else None)
            if name in {"admin_appeals", "appeal"}:
                return deepcopy(self._query(s, actor, name, **params))
            result = self._query(s, self.student_actor(s, actor), name, **params)
            if name == "me" and actor.role == "admin":
                admin = self.row(s, "admins", int(actor.subject))
                result.update(admin_id=admin["admin_id"], username=admin["username"])
            return deepcopy(result)

    @staticmethod
    def page(values, offset=0, limit=20):
        return {"items": values[offset:offset + limit], "total": len(values), "offset": offset, "limit": limit}

    def _query(self, s, actor, name, **p):
        if name == "me":
            return {**self.public_student(self.row(s, "students", actor.subject)),
                    "total_earned": self.total_earned(s, actor.subject),
                    "credit_score": self.credit_score(s, actor.subject)}
        if name == "earnings":
            return {"total_earned": self.total_earned(s, actor.subject)}
        if name == "credit_ledger":
            values = []
            for entry in reversed(s.find("credit_ledger", student_id=actor.subject)):
                if entry["student_id"] == actor.subject:
                    source = next(({"type": t, **s.table(t)[entry["credit_ledger_id"]]}
                                   for t in ["acceptance_credit", "review_credit", "credit_adjustments"]
                                   if entry["credit_ledger_id"] in s.table(t)), None)
                    values.append({**entry, "source": source})
            return self.page(values, p["offset"], p["limit"])
        if name in {"locations", "map"}:
            values = []
            counts = {}
            for task in s.find("tasks", status="OPEN"):
                if task["deadline"] > self.clock():
                    loc_id = task["pickup_location_id"]
                    counts[loc_id] = counts.get(loc_id, 0) + 1
            aliases_by_location = {}
            for alias in s.table("location_aliases").values():
                aliases_by_location.setdefault(alias["location_id"], []).append(alias["alias"])
            for loc in s.table("locations").values():
                aliases = aliases_by_location.get(loc["location_id"], [])
                if p.get("q") and not any(p["q"].casefold() in x.casefold() for x in [loc["name"], *aliases]):
                    continue
                values.append({**loc, "aliases": aliases, "open_task_count": counts.get(loc["location_id"], 0)})
            return {"items": values}
        if name in {"tasks", "my_tasks"}:
            filters = {field: p[field] for field in ("status", "campus", "pickup_location_id", "delivery_location_id") if p.get(field)}
            if name == "my_tasks":
                filters["publisher_id"] = actor.subject
            values = s.find("tasks", **filters)
            if p.get("status") == "OPEN":
                values = [t for t in values if t["deadline"] > self.clock()]
            if p.get("q"):
                values = [t for t in values if p["q"].casefold() in (t["title"] + " " + (t["description"] or "")).casefold()]
            values.sort(key=lambda t: (t["reward"], t["task_id"]) if p.get("sort") == "reward_desc" else (t["published_at"], t["task_id"]), reverse=True)
            page = self.page(values, p["offset"], p["limit"])
            return {**page, "items": [self.task_view(s, t, actor) for t in page["items"]]}
        if name == "task":
            task = self.row(s, "tasks", p["id"])
            publisher_id = task["publisher_id"]
            publisher = self.row(s, "students", publisher_id)
            return {**self.task_view(s, task, actor),
                    "publisher_profile": {"name": publisher["name"], "credit_score": self.credit_score(s, publisher_id)}}
        if name in {"my_acceptances", "task_acceptances"}:
            values = list(s.table("acceptances").values())
            if name == "task_acceptances":
                task = self.row(s, "tasks", p["id"])
                values = [a for a in values if a["task_id"] == p["id"]]
                if task["publisher_id"] != actor.subject:
                    values = [a for a in values if a["acceptor_id"] == actor.subject]
            else:
                values = [a for a in values if a["acceptor_id"] == actor.subject]
            values = [{**a, "status": a["end_type"] or "ACTIVE"} for a in reversed(values)]
            return self.page(values, p["offset"], p["limit"])
        if name == "acceptance_contact":
            return self.acceptance_contact(s, actor, p["id"])
        if name == "acceptance":
            a = self.row(s, "acceptances", p["id"])
            t = self.row(s, "tasks", a["task_id"])
            require(actor.subject in {a["acceptor_id"], t["publisher_id"]},
                    "FORBIDDEN", "只能查看本人相关接单", 403)
            acceptor_id = a["acceptor_id"]
            student = self.row(s, "students", acceptor_id)
            profile = {"name": student["name"], "credit_score": self.credit_score(s, acceptor_id),
                       "completed_count": len(s.find("acceptances", acceptor_id=acceptor_id, end_type="COMPLETED"))}
            return {**a, "status": a["end_type"] or "ACTIVE", "acceptor_profile": profile,
                    "images": [self.image_view(i) for i in s.find("images", acceptance_id=a["acceptance_id"])],
                    "reviews": s.find("reviews", acceptance_id=a["acceptance_id"])}
        if name in {"appeals", "appeal", "admin_appeals"}:
            if name == "appeal":
                a = self.row(s, "appeals", p["id"])
                require(actor.role == "admin" or a["appellant_id"] == actor.subject, "FORBIDDEN", "无权查看该申诉", 403)
                task = self.row(s, "tasks", a["task_id"])
                return {**a, "task": {field: task[field] for field in ("task_id", "title", "status", "reward")}}
            filters = {field: p[field] for field in ("status", "task_id") if p.get(field)}
            if name == "appeals":
                filters["appellant_id"] = actor.subject
            values = list(reversed(s.find("appeals", **filters)))
            page = self.page(values, p["offset"], p["limit"])
            if name == "admin_appeals":
                student_id = self.student_actor(s, actor).subject
                page["items"] = [{**appeal, "can_review": appeal["status"] == "PENDING"
                                  and not self.order_participant(s, appeal["task_id"], student_id)}
                                 for appeal in page["items"]]
            return page
        raise BusinessError("NOT_FOUND", "查询不存在", 404)

    @staticmethod
    def image_view(image):
        return {**image, "file_path": f"/api/v1/images/{image['image_id']}/content"}

    def image_content(self, actor, image_id):
        with self.store.transaction(write=False) as s:
            self.assert_actor(s, actor)
            im = self.row(s, "images", image_id)
            if im["acceptance_id"] is not None:
                self._query(s, self.student_actor(s, actor), "acceptance", id=im["acceptance_id"])
            content = s.blobs.get(image_id)
            if content is None:
                file_path = im["file_path"]
                require(re.fullmatch(r"images/(?:item_[0-8]|PICKUP|DELIVERY)\.svg", file_path) is not None,
                        "IMAGE_NOT_FOUND", "图片文件不存在", 404)
                image_root = (self.settings.data_path() / "images").resolve()
                file = (image_root / file_path.split("/")[1]).resolve()
                require(file.parent == image_root and file.is_file(), "IMAGE_NOT_FOUND", "图片文件不存在", 404)
                return file.read_bytes(), "image/svg+xml"
            mime = "image/png" if content.startswith(b"\x89PNG") else "image/jpeg" if content.startswith(b"\xff\xd8") else "image/webp"
            return content, mime
