"""Read model shared by the browser and the WeChat client."""
from collections import defaultdict

from .security import Principal


def group(rows, field):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row[field]].append(row)
    return grouped


def client_state(service, actor, task_id=None):
    with service.store.transaction(write=False) as state:
        admin = actor is not None and actor.role == "admin"
        if actor is not None:
            service.assert_actor(state, actor)
            viewer = service.student_actor(state, actor)
        else:
            viewer = Principal("visitor", "")
        sid = viewer.subject
        now = service.clock()

        if task_id is None:
            tasks = list(state.table("tasks").values())
            tasks.sort(key=lambda task: (task["published_at"], task["task_id"]), reverse=True)
            packages = {row["task_id"]: row for row in state.table("packages").values()}
            items = group(state.table("items").values(), "package_id")
            acceptance_groups = group(state.table("acceptances").values(), "task_id")
        else:
            tasks = [service.row(state, "tasks", task_id)]
            packages = {row["task_id"]: row for row in state.find("packages", task_id=task_id)}
            items = group(state.find("items", package_id=packages[task_id]["package_id"]), "package_id")
            acceptance_groups = {task_id: state.find("acceptances", task_id=task_id)}

        task_records = []
        acceptance_records = []
        contacts = {}
        profiles = {}
        contact_values = {}
        earned = 0
        number_published = number_accepted = number_completed = 0
        visible_profiles = {sid} if sid else set()

        for task in tasks:
            tid = task["task_id"]
            rows = acceptance_groups[tid] if tid in acceptance_groups else []
            active = next((row for row in reversed(rows) if row["ended_at"] is None), None)
            participant = bool(sid) and task["publisher_id"] == sid
            current_acceptor = service.acceptance_is_current(task, active, now) and active["acceptor_id"] == sid
            number_published += participant
            visible_profiles.add(task["publisher_id"])

            if task_id is not None:
                view = service.task_view(state, task, viewer)
            else:
                package = packages[tid]
                expiry = None
                if task["status"] == "EXPIRED":
                    expiry = "ACCEPTED_NOT_PICKED_UP" if any(row["end_type"] == "TIMEOUT" for row in rows) else "UNACCEPTED"
                view = {**task, "expiry_reason": expiry,
                        "active_acceptance_id": active["acceptance_id"] if active else None,
                        "pickup_detail": task["pickup_detail"] if participant or current_acceptor else "",
                        "delivery_detail": task["delivery_detail"] if participant or current_acceptor else "",
                        "package": {**package, "items": [
                            {**item, "location_detail": item["location_detail"] if participant or current_acceptor else None,
                             "images": []} for item in items[package["package_id"]]]}}
            task_records.append(view)

            for row in rows:
                is_acceptor = bool(sid) and row["acceptor_id"] == sid
                if is_acceptor:
                    number_accepted += 1
                    if row["end_type"] == "COMPLETED" and task["status"] == "COMPLETED":
                        number_completed += 1
                        earned += task["reward"]
                if not participant and not is_acceptor:
                    continue
                aid = row["acceptance_id"]
                visible_profiles.add(row["acceptor_id"])
                acceptance_records.append({**row, "images": [
                    service.image_view(image) for image in state.find("images", acceptance_id=aid)] if task_id else [],
                    "reviews": state.find("reviews", acceptance_id=aid)})
                if row is active:
                    contact = service.acceptance_contact(state, viewer, aid)
                    contacts[str(tid)] = contact
                    if contact["contact"]:
                        other = row["acceptor_id"] if participant else task["publisher_id"]
                        contact_values[str(tid)] = {"student_id": other, "contact": contact["contact"]}

        if task_id is None:
            scores = defaultdict(int)
            for entry in state.table("credit_ledger").values():
                scores[entry["student_id"]] += entry["score_change"]
            students = (row for row in state.table("students").values() if row["student_id"] in visible_profiles
                        or (admin and row["account_status"] == "ACTIVE"))
        else:
            scores = {student_id: service.credit_score(state, student_id) - 100 for student_id in visible_profiles}
            students = (service.row(state, "students", student_id) for student_id in visible_profiles)

        for student in students:
            student_id = student["student_id"]
            profiles[student_id] = {"student_id": student_id, "name": student["name"],
                                    "credit_score": 100 + scores[student_id]}

        account = None
        appeals = []
        notifications = []
        adjustments = []
        if sid and task_id is None:
            notifications = sorted(state.find("notifications", student_id=sid),
                                   key=lambda row: row["notification_id"], reverse=True)
            for entry in state.find("credit_ledger", student_id=sid):
                adjustment = state.table("credit_adjustments").get(entry["credit_ledger_id"])
                if adjustment:
                    adjustments.append({**entry, **adjustment})
            adjustments.sort(key=lambda row: row["credit_ledger_id"], reverse=True)
            owner = service.row(state, "students", sid)
            contact = state.table("student_contacts").get(sid)
            account = {**service.public_student(owner), "total_earned": earned, "credit_score": 100 + scores[sid],
                       "published_count": number_published, "accepted_count": number_accepted,
                       "completed_count": number_completed, "contact": contact["contact"] if contact else None}
            account["close_state"] = service.close_state(state, sid)
            if admin:
                original = service.row(state, "admins", int(actor.subject))
                account.update(admin_id=original["admin_id"], username=original["username"])
            appeal_rows = state.find("appeals", **({} if admin else {"appellant_id": sid}))
            task_by_id = {task["task_id"]: task for task in tasks}
            appeals = [{**row, "task": {field: task_by_id[row["task_id"]][field] for field in
                                       ("task_id", "title", "status", "reward")},
                        "can_review": admin and row["status"] == "PENDING"
                        and not service.order_participant(state, row["task_id"], sid)} for row in appeal_rows]

        student_rows = list(state.table("students").values())
        public_stats = {
            "students": sum(row["account_status"] == "ACTIVE" for row in student_rows),
            "registered_students": len(student_rows),
            "admins": len(state.table("admins")),
        }

        return {"tasks": task_records, "acceptances": acceptance_records,
                "locations": service._query(state, viewer, "locations")["items"] if task_id is None else [],
                "profiles": profiles, "account": account, "contacts": contacts,
                "contact_values": contact_values, "appeals": appeals,
                "notifications": notifications, "credit_adjustments": adjustments,
                "public_stats": public_stats}
