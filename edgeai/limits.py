"""Per-principal budgets for the expensive endpoints.

Diffusion is the only thing here that can genuinely hurt: run enough of it
concurrently and the machine is unusable for everyone. Live catalog scans are
second, because they borrow other people's bandwidth. Uploads are third.

The limits are token buckets, one per (principal, action), refilled continuously
and kept in memory. That means they reset when the service restarts, which is the
right trade for a single-process local service: no database churn, and nothing to
clean up. The operator credential is never limited — it is the machine owner.
"""
from __future__ import annotations

import threading
import time


class Limited(Exception):
    """Raised instead of charging. Carries a plain retry hint for the client."""

    def __init__(self, action: str, retry_after: float):
        self.action = action
        self.retry_after = max(1, int(round(retry_after)))
        super().__init__(f"Rate limit reached for {action}. Try again in "
                         f"{self.retry_after} seconds.")


class Bucket:
    __slots__ = ("capacity", "per_second", "tokens", "updated")

    def __init__(self, capacity: float, per_second: float):
        self.capacity = float(capacity)
        self.per_second = per_second
        self.tokens = float(capacity)
        self.updated = time.monotonic()

    def charge(self, cost: float = 1.0) -> float:
        """Take `cost` tokens. Returns seconds to wait, or 0 when charged."""
        now = time.monotonic()
        self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.per_second)
        self.updated = now
        if self.tokens >= cost:
            self.tokens -= cost
            return 0.0
        if self.per_second <= 0:
            return float("inf")
        return (cost - self.tokens) / self.per_second


class RateLimiter:
    """Capacity limits per hour, shared across one principal's actions."""

    def __init__(self, rules: dict[str, int]):
        # rules maps an action name to how many are allowed per hour.
        self.rules = {name: max(0, int(per_hour)) for name, per_hour in rules.items()}
        # Credential attempts are always bounded, even when an operator cheaply
        # turns the GPU limits off: unlimited scrypt is a denial-of-service on
        # the box, and that is a different worry from unlimited diffusion.
        self.rules.setdefault("credential", 30)
        self.buckets: dict[tuple[str, str], Bucket] = {}
        self.lock = threading.Lock()

    def check(self, principal: str, action: str, cost: float = 1.0) -> None:
        """Raise Limited when the principal is out of budget for `action`."""
        per_hour = self.rules.get(action)
        if per_hour is None or per_hour <= 0:
            return
        key = (principal, action)
        with self.lock:
            bucket = self.buckets.get(key)
            if bucket is None:
                # Full bucket at start, refilling at the hourly rate.
                bucket = Bucket(per_hour, per_hour / 3600.0)
                self.buckets[key] = bucket
            wait = bucket.charge(cost)
        if wait:
            raise Limited(action, wait if wait != float("inf") else 3600)

    def remaining(self, principal: str, action: str) -> int | None:
        per_hour = self.rules.get(action)
        if not per_hour:
            return None
        with self.lock:
            bucket = self.buckets.get((principal, action))
        if bucket is None:
            return per_hour
        return int(max(0, bucket.tokens))

    def forget(self, principal: str) -> None:
        with self.lock:
            for key in [k for k in self.buckets if k[0] == principal]:
                del self.buckets[key]
