"""Link administrator profiles and add accounts from a JSON array on stdin."""
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.mysql_store import MySQLStore
from app.service import CampusService


def provision(service, records):
    if not isinstance(records, list):
        raise ValueError("管理员导入数据必须是数组")
    for record in records:
        if not isinstance(record, dict) or set(record) != {"username", "password_hash", "contact"}:
            raise ValueError("每条记录须包含 username、password_hash、contact")
        if not all(isinstance(value, str) and value == value.strip() for value in record.values()):
            raise ValueError("管理员导入字段必须是去除首尾空格后的文本")
        if not 1 <= len(record["username"]) <= 64 or not 1 <= len(record["contact"]) <= 128:
            raise ValueError("管理员用户名或联系方式长度无效")
        if not re.fullmatch(r"pbkdf2_sha256\$[1-9][0-9]{0,6}\$[0-9a-f]{32}\$[0-9a-f]{64}", record["password_hash"]):
            raise ValueError("管理员导入必须使用后端哈希格式")
        if int(record["password_hash"].split("$")[1]) > 2_000_000:
            raise ValueError("管理员密码哈希的迭代次数超出后端支持范围")
    if len({record["username"].casefold() for record in records}) != len(records):
        raise ValueError("导入存在重复的管理员用户名")

    with service.store.transaction() as state:
        admins = {row["username"]: row for row in state.table("admins").values()}
        added = 0
        for record in records:
            username = record["username"]
            admin = admins.get(username)
            if admin is None:
                admin = service.add(state, "admins", "admin_id", username=username,
                                    name=username, password_hash=record["password_hash"])
                admins[username] = admin
                added += 1
            elif admin["password_hash"] != record["password_hash"]:
                raise ValueError("已有同名管理员，原有账号保持不变")

            student = service.ensure_admin_student(state, admin)
            student_id = student["student_id"]
            contact = state.table("student_contacts").get(student_id)
            if contact is None:
                state.table("student_contacts")[student_id] = {
                    "student_id": student_id, "contact": record["contact"]}
            elif contact["contact"] != record["contact"]:
                raise ValueError("现有联系方式与导入数据冲突")

        for admin in admins.values():
            service.ensure_admin_student(state, admin)
    return added, len(admins)


def main():
    settings = Settings.from_env()
    if settings.storage != "mysql":
        raise RuntimeError("管理员导入需要 MySQL 存储")
    service = CampusService(MySQLStore(settings), settings)
    added, linked = provision(service, json.load(sys.stdin))
    print(f"新增管理员 {added}，已关联学生档案的管理员共 {linked}")


if __name__ == "__main__":
    main()
