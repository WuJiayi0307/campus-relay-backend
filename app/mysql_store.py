"""MySQL 8 storage for the V3.1 tables and the backend's auxiliary tables."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json

from fastapi.encoders import jsonable_encoder
import pymysql
from pymysql.cursors import DictCursor

CAMPUS_TZ = timezone(timedelta(hours=8))

# Parent tables precede children for writes within one transaction.
TABLES = {
    "students": ("Student", "student_id"),
    "locations": ("Location", "location_id"),
    "location_aliases": ("LocationAlias", "location_id", "alias"),
    "admins": ("Administrator", "admin_id"),
    "admin_students": ("BackendAdministratorStudent", "admin_id"),
    "tasks": ("Task", "task_id"),
    "acceptances": ("TaskAcceptance", "acceptance_id"),
    "student_contacts": ("BackendStudentContact", "student_id"),
    "contact_requests": ("BackendContactRequest", "acceptance_id", "requester_id"),
    "packages": ("ItemPackage", "package_id"),
    "items": ("Item", "item_id"),
    "images": ("Image", "image_id"),
    "credit_ledger": ("CreditLedger", "credit_ledger_id"),
    "appeals": ("Appeal", "appeal_id"),
    "reviews": ("Review", "review_id"),
    "acceptance_credit": ("AcceptanceCredit", "credit_ledger_id"),
    "review_credit": ("ReviewCredit", "credit_ledger_id"),
    "credit_adjustments": ("BackendCreditAdjustment", "credit_ledger_id"),
    "notifications": ("BackendNotification", "notification_id"),
    "task_time_slots": ("BackendTaskTimeSlot", "task_id", "date", "slot_id"),
    "sessions": ("BackendSession", "token_digest"),
    "idempotency": ("BackendIdempotency", "role", "subject", "request_key"),
    "blobs": ("BackendImageBlob", "image_id"),
}


def connect(settings, *, use_database=True, **options):
    return pymysql.connect(host=settings.mysql_host, port=settings.mysql_port, user=settings.mysql_user,
        password=settings.mysql_password or "", database=settings.mysql_database if use_database else None,
        charset="utf8mb4", binary_prefix=True, cursorclass=DictCursor,
        connect_timeout=5, read_timeout=30, write_timeout=30, **options)


def sql_value(value):
    if isinstance(value, datetime):
        return value.astimezone(CAMPUS_TZ).replace(tzinfo=None)
    return value


def from_sql(value):
    if isinstance(value, datetime):
        return value.replace(tzinfo=CAMPUS_TZ).astimezone(timezone.utc)
    if isinstance(value, Decimal):
        return float(value)
    return value


class SqlTable:
    """Keep references editable within a transaction and flush only changed rows."""

    def __init__(self, cursor, table, keys):
        self.cursor, self.name, self.keys = cursor, table, keys
        self.original = {}
        self.rows = {}

    def key_parts(self, key):
        return key if len(self.keys) > 1 else (key,)

    def get(self, key, default=None):
        if key in self.rows:
            return self.rows[key] if self.rows[key] is not None else default
        rows = self.find(**dict(zip(self.keys, self.key_parts(key), strict=True)))
        return rows[0] if rows else default

    def __getitem__(self, key):
        row = self.get(key)
        if row is None:
            raise KeyError(key)
        return row

    def __contains__(self, key):
        return self.get(key) is not None

    def __setitem__(self, key, row):
        self.rows[key] = row

    def pop(self, key, default=None):
        row = self.get(key)
        if row is None:
            return default
        self.rows[key] = None
        return row

    def values(self):
        return self.find()

    def find(self, **fields):
        where = " AND ".join(f"`{field}` <=> %s" for field in fields)
        order = ",".join(f"`{field}`" for field in self.keys)
        query = f"SELECT * FROM `{self.name}`" + (f" WHERE {where}" if where else "")
        self.cursor.execute(query + f" ORDER BY {order}", tuple(map(sql_value, fields.values())))
        keys = []
        for raw in self.cursor.fetchall():
            parts = tuple(raw[field] for field in self.keys)
            key = parts[0] if len(parts) == 1 else parts
            if key not in self.rows:
                row = {column: from_sql(value) for column, value in raw.items()}
                self.original[key] = row.copy()
                self.rows[key] = row
            keys.append(key)
        matched = set(keys)
        keys.extend(key for key, row in self.rows.items() if key not in matched and row is not None
                    and row != self.original.get(key))
        return [self.rows[key] for key in keys if self.rows[key] is not None and
                all(self.rows[key][field] == value for field, value in fields.items())]

    def flush(self):
        where = " AND ".join(f"`{field}`=%s" for field in self.keys)
        for key, row in self.rows.items():
            before = self.original.get(key)
            if row == before:
                continue
            if row is None:
                self.cursor.execute(f"DELETE FROM `{self.name}` WHERE {where}", self.key_parts(key))
                continue
            changes = {field: sql_value(value) for field, value in row.items()
                       if before is None or value != before[field]}
            if before is None:
                columns = ",".join(f"`{field}`" for field in changes)
                placeholders = ",".join("%s" for _ in changes)
                self.cursor.execute(f"INSERT INTO `{self.name}` ({columns}) VALUES ({placeholders})", tuple(changes.values()))
            else:
                columns = ",".join(f"`{field}`=%s" for field in changes)
                self.cursor.execute(f"UPDATE `{self.name}` SET {columns} WHERE {where}",
                                    (*changes.values(), *self.key_parts(key)))


class AuxiliaryMap:
    def __init__(self, table, payload=None):
        self.table, self.payload = table, payload

    def get(self, key, default=None):
        row = self.table.get(key)
        if row is None:
            return default
        if self.payload == "result":
            return {"fingerprint": row["fingerprint"], "result": json.loads(row["result"])}
        if self.payload:
            return row[self.payload]
        return {field: value for field, value in row.items() if field not in self.table.keys}

    def __getitem__(self, key):
        result = self.get(key)
        if result is None:
            raise KeyError(key)
        return result

    def __setitem__(self, key, value):
        row = dict(zip(self.table.keys, self.table.key_parts(key), strict=True))
        if self.payload == "result":
            row.update(fingerprint=value["fingerprint"], result=json.dumps(jsonable_encoder(value["result"]), ensure_ascii=False))
        elif self.payload:
            row[self.payload] = value
        else:
            row.update(value)
        self.table[key] = row

    def pop(self, key, default=None):
        return self.table.pop(key, default)


class SqlState:
    def __init__(self, cursor):
        self.cursor = cursor
        self.tables = {name: SqlTable(cursor, table, keys) for name, (table, *keys) in TABLES.items()}
        self.counters = {}
        self.sessions = AuxiliaryMap(self.table("sessions"))
        self.idempotency = AuxiliaryMap(self.table("idempotency"), "result")
        self.blobs = AuxiliaryMap(self.table("blobs"), "content")

    def table(self, name):
        return self.tables[name]

    def find(self, name, **fields):
        return self.table(name).find(**fields)

    def revoke_sessions(self, role, subject):
        for session in self.find("sessions", role=role, subject=subject):
            self.sessions.pop(session["token_digest"])

    def next_id(self, name):
        if name not in self.counters:
            table = self.table(name)
            self.cursor.execute(f"SELECT COALESCE(MAX(`{table.keys[0]}`),0) AS last_id FROM `{table.name}`")
            self.counters[name] = self.cursor.fetchone()["last_id"]
        self.counters[name] += 1
        return self.counters[name]

    def flush(self):
        for table in self.tables.values():
            table.flush()


class MySQLStore:
    backend = "mysql"

    def __init__(self, settings):
        self.settings = settings
        with connect(settings) as connection, connection.cursor() as cursor:
            cursor.execute("SELECT id FROM BackendWriteLock WHERE id=1")
            if not cursor.fetchone():
                raise RuntimeError("MySQL 后端迁移未完成，请先运行 scripts/setup_mysql.py")

    @contextmanager
    def transaction(self, *, write=True):
        with connect(self.settings) as connection, connection.cursor() as cursor:
            try:
                if write:
                    # A database row lock serializes operations across backend processes.
                    # Acquire it before any reads that establish the transaction snapshot.
                    cursor.execute("SELECT id FROM BackendWriteLock WHERE id=1 FOR UPDATE")
                    if not cursor.fetchone():
                        raise RuntimeError("BackendWriteLock 缺少锁记录")
                else:
                    cursor.execute("START TRANSACTION READ ONLY")
                state = SqlState(cursor)
                yield state
                if write:
                    state.flush()
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
