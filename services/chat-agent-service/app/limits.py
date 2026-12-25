"""
How often the assistant may be asked.

The free tier allows 15 model calls a minute and an answer needs about two, so
one eager user could otherwise use up the assistant for everybody.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable

WINDOW_SECONDS = 60.0


class Limits:
    """
    Questions of the last minute, counted in this process.

    That fits one replica. Two of them would allow twice as much.
    """

    def __init__(
        self, per_user: int, overall: int, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._per_user = per_user
        self._overall = overall
        self._clock = clock
        self._by_user: dict[str, deque[float]] = {}
        self._with_model: deque[float] = deque()
        self._lock = threading.Lock()  # requests are checked in a pool of threads

    def admit(self, user_id: str) -> float:
        """Count a question; when it is one too many, the seconds to wait instead."""
        with self._lock:
            oldest = self._clock() - WINDOW_SECONDS
            self._by_user = {
                user: times for user, times in self._by_user.items() if times[-1] > oldest
            }
            times = self._by_user.setdefault(user_id, deque())
            return self._count(times, self._per_user)

    def take_model(self) -> bool:
        """Count an answer by the model; False when this minute has none left."""
        with self._lock:
            return self._count(self._with_model, self._overall) == 0

    def _count(self, times: deque[float], limit: int) -> float:
        now = self._clock()
        while times and times[0] <= now - WINDOW_SECONDS:
            times.popleft()
        if len(times) >= limit:
            return times[0] + WINDOW_SECONDS - now
        times.append(now)
        return 0
