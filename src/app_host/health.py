"""Waiting for the health check of an app after it started."""

import time
from collections.abc import Callable
from datetime import timedelta

import httpx


def wait_healthy(
    url: str,
    timeout: timedelta,
    client: httpx.Client,
    interval: float = 1.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[bool, str]:
    """Ask url until it answers 2xx or timeout is over.
    Returns (healthy, what happened last) for the update log."""
    deadline = clock() + timeout.total_seconds()
    last = "no answer yet"
    while True:
        try:
            response = client.get(url, timeout=5.0)
            if response.is_success:
                return True, f"{url} answered {response.status_code}"
            last = f"{url} answered {response.status_code}"
        except httpx.HTTPError as e:
            last = f"{url}: {e.__class__.__name__}"
        if clock() >= deadline:
            return False, f"not healthy after {int(timeout.total_seconds())} s, last: {last}"
        sleep(interval)
