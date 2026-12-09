"""内存演示存储与服务层的数据访问约定。"""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from threading import RLock
from typing import Any, Protocol

TABLES = ("students", "locations", "location_aliases", "tasks", "acceptances",
          "packages", "items", "images",
          "reviews", "credit_ledger", "acceptance_credit", "review_credit",
          "appeals", "admins", "admin_students", "time_slots", "task_time_slots",
          "student_contacts", "contact_requests", "credit_adjustments", "notifications")


@dataclass
class State:
    tables: dict[str, dict[Any, dict]] = field(default_factory=lambda: {n: {} for n in TABLES})
    counters: dict[str, int] = field(default_factory=dict)
    sessions: dict = field(default_factory=dict)
    idempotency: dict = field(default_factory=dict)
    blobs: dict[int, bytes] = field(default_factory=dict)

    def table(self, name):
        return self.tables[name]

    def find(self, name, **filters):
        return [row for row in self.table(name).values()
                if all(row[field] == value for field, value in filters.items())]

    def next_id(self, name):
        self.counters[name] = self.counters.get(name, 0) + 1
        return self.counters[name]

    def revoke_sessions(self, role, subject):
        for digest, session in list(self.sessions.items()):
            if session["role"] == role and session["subject"] == subject:
                self.sessions.pop(digest)


class Store(Protocol):
    backend: str

    def transaction(self, *, write: bool = True): ...


class MemoryStore:
    backend = "memory"

    def __init__(self):
        self._state = State()
        self._lock = RLock()

    @contextmanager
    def transaction(self, *, write=True):
        with self._lock:
            before = deepcopy(self._state) if write else None
            try:
                yield self._state
            except BaseException:
                if write:
                    self._state = before
                raise

