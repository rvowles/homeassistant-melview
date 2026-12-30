"""Keeps the number of requests to MelView down, whatever else goes wrong.

Every request passes through here. There are two limits:

- a budget: a burst is fine, but over time only so many requests a minute;
- a pause after repeated failures, longer each time, so that a service in trouble is
  not asked again and again.

One Throttle is shared by everything that uses an account and outlives a reload.
"""

from __future__ import annotations

import time

# Enough to set up an account and then run a scene for every zone of a large unit.
BURST = 30
PER_MINUTE = 12
# Commands leave this much of the budget for reading the state.
RESERVED = 6

# Pause after the second failure in a row, doubled at each further one.
FIRST_PAUSE = 120
MAX_PAUSE = 600
# The longest we let the service itself ask for.
MAX_RETRY_AFTER = 3600


class Throttle:
    """Decides whether a request may be made now."""

    def __init__(self) -> None:
        """Start with the whole burst available."""
        self._budget = float(BURST)
        self._counted = time.monotonic()
        self._failures = 0
        self._paused_until = 0.0

    def refusal(self, *, command: bool = False) -> str | None:
        """Return why a request may not be made now, or None if it may."""
        now = time.monotonic()
        if (left := self._paused_until - now) > 0:
            return f"MelView is not working properly, waiting {left:.0f} s before trying again"
        self._refill(now)
        if self._budget < 1 + (RESERVED if command else 0):
            return "too many requests to MelView, try again in a minute"
        return None

    def spend(self) -> None:
        """Count a request."""
        self._refill(time.monotonic())
        self._budget -= 1

    def succeeded(self) -> None:
        """Note that the service works."""
        self._failures = 0

    def failed(self, retry_after: float = 0) -> None:
        """Note a failure. The service may have said how long to stay away."""
        self._failures += 1
        pause = 0.0
        if self._failures > 1:
            # The exponent is capped only to keep the number small.
            pause = min(FIRST_PAUSE * 2 ** min(self._failures - 2, 10), MAX_PAUSE)
        pause = max(pause, min(retry_after, MAX_RETRY_AFTER))
        self._paused_until = time.monotonic() + pause

    def _refill(self, now: float) -> None:
        self._budget = min(
            BURST, self._budget + (now - self._counted) * PER_MINUTE / 60
        )
        self._counted = now
