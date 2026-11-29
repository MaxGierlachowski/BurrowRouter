"""Shared provider error type, health tracking and daily request budgets."""

from datetime import datetime

from app.db import Database, utcnow
from app.models import ProviderStatus


class ProviderError(Exception):
    """A provider failed in a way we can explain to the user."""

    def __init__(self, provider: str, code: str, message: str):
        super().__init__(message)
        self.provider = provider
        self.code = code
        self.message = message


class Health:
    """Tracks last success/error per provider and enforces daily request budgets."""

    def __init__(self, db: Database):
        self.db = db
        self._status: dict[str, dict[str, datetime | str | None]] = {}
        self.limits: dict[str, int] = {}
        self.slots: dict[str, str] = {}

    def register(self, name: str, slot: str, daily_limit: int | None = None) -> None:
        self.slots[name] = slot
        if daily_limit is not None:
            self.limits[name] = daily_limit
        self._status.setdefault(name, {"last_error": None, "last_error_at": None, "last_ok_at": None})

    def spend(self, name: str, counter: str | None = None) -> None:
        """Count one paid request. Raises when the daily hard limit is reached."""
        key = counter or name
        limit = self.limits.get(key)
        if limit is not None and self.db.budget_count(key) >= limit:
            raise ProviderError(name, "budget_exceeded", f"Tageslimit für {key} erreicht ({limit} Anfragen).")
        self.db.budget_increment(key)

    def ok(self, name: str) -> None:
        self._status.setdefault(name, {})["last_ok_at"] = utcnow()

    def error(self, name: str, message: str) -> None:
        entry = self._status.setdefault(name, {})
        entry["last_error"] = message
        entry["last_error_at"] = utcnow()

    def report(self) -> list[ProviderStatus]:
        result = []
        for name, entry in self._status.items():
            last_ok = entry.get("last_ok_at")
            last_err = entry.get("last_error_at")
            ok = last_err is None or (
                isinstance(last_ok, datetime) and isinstance(last_err, datetime) and last_ok > last_err
            )
            result.append(
                ProviderStatus(
                    slot=self.slots.get(name, "?"),
                    name=name,
                    ok=ok,
                    last_error=str(entry["last_error"]) if isinstance(entry.get("last_error"), str) else None,
                    last_error_at=last_err if isinstance(last_err, datetime) else None,
                    last_ok_at=last_ok if isinstance(last_ok, datetime) else None,
                    calls_today=self.db.budget_count(name),
                    daily_limit=self.limits.get(name),
                )
            )
        return result
