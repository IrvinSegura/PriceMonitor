"""How often one person may do something costly, such as adding a product: each add reads a
store's page, maybe in one of the few browser pages the dashboard and the bot share."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable

# Past this many keys, the idle ones are dropped on the next event.
_MAX_TRACKED_KEYS = 1000
# Products one person (not an admin) may add a minute: PM_ADDS_PER_MINUTE's default.
DEFAULT_ADDS_PER_MINUTE = 6
TOO_FAST = "You are adding products too fast; wait a minute and try again."


class RateLimit:
    """At most `limit` events per key in any `window_seconds`. Kept in memory: the dashboard
    is one process, and a restart forgetting the counts costs nothing."""

    def __init__(
        self,
        limit: int,
        window_seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limit = limit
        self._window = window_seconds
        self._clock = clock
        self._events: dict[int, deque[float]] = {}

    def allow(self, key: int) -> bool:
        """Counts an event for `key` and says whether it is within the limit; one that is
        not is not counted, so waiting out the window is always enough."""
        now = self._clock()
        events = self._events.setdefault(key, deque())
        while events and now - events[0] >= self._window:
            events.popleft()
        if len(events) >= self._limit:
            return False
        events.append(now)
        self._forget_idle(now)
        return True

    def _forget_idle(self, now: float) -> None:
        # Keys whose last event left the window: without this, every user who ever added a
        # product would keep an entry for as long as the process runs.
        if len(self._events) > _MAX_TRACKED_KEYS:
            idle = [key for key, events in self._events.items() if now - events[-1] >= self._window]
            for key in idle:
                del self._events[key]


def product_adds(per_minute: int) -> RateLimit:
    """The limit on adding products, per account id (PM_ADDS_PER_MINUTE)."""
    return RateLimit(per_minute, 60.0)
