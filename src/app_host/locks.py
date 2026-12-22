"""One action per app at a time: a backup and an update of the same app
never run together. Different apps don't block each other."""

import threading
from collections.abc import Iterator
from contextlib import contextmanager


class AppLocks:
    def __init__(self):
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}

    def _lock(self, app: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(app, threading.Lock())

    @contextmanager
    def hold(self, app: str) -> Iterator[None]:
        """Wait until the app is free, e.g. an update waits for a running backup."""
        with self._lock(app):
            yield

    @contextmanager
    def try_hold(self, app: str) -> Iterator[bool]:
        """Take the app if it is free; yields whether it was taken. The
        scheduler skips a busy app and tries again on the next tick."""
        lock = self._lock(app)
        taken = lock.acquire(blocking=False)
        try:
            yield taken
        finally:
            if taken:
                lock.release()

    def take_for_good(self, app: str) -> None:
        """Wait until the app is free and keep it: before app-host exits for
        a restart, so no backup or update is cut off halfway."""
        self._lock(app).acquire()


LOCKS = AppLocks()
