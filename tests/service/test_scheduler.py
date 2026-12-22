import asyncio
import logging
import threading
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import TZPATH, ZoneInfo

import httpx

from app_host import scheduler as scheduler_module
from app_host.registry import Ghcr
from app_host.scheduler import Scheduler, _every, local_timezone
from app_host.store import Store

from .fakes import FakeDocker
from .test_backup import installed  # noqa: F401 - fixture

T0 = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


def registry():
    def answer(request):
        if request.url.path == "/token":
            return httpx.Response(200, json={"token": "t"})
        return httpx.Response(200, json={"tags": ["v1.0.0", "v1.1.0"]})
    return Ghcr(httpx.Client(transport=httpx.MockTransport(answer)))


def scheduler(paths, config, clock):
    return Scheduler(Store(paths, config), FakeDocker(), httpx.Client(), registry(), "http://vm:8090",
                     local_tz=UTC, clock=clock)


def test_minute_writes_status_and_notices_changes(paths, installed):  # noqa: F811
    config, files = installed
    files.status_dir.mkdir()
    s = scheduler(paths, config, lambda: T0)
    s.minute()
    assert (files.status_dir / "status.json").is_file()
    assert s.store.app_state("brau-app").first_unsaved_change_at == T0


def test_updates_note_the_latest_version(paths, installed):  # noqa: F811
    config, _ = installed
    s = scheduler(paths, config, lambda: T0)
    s.updates()
    assert s.store.app_state("brau-app").latest_version == "v1.1.0"


def test_a_failing_tick_does_not_stop_the_next(paths, installed, monkeypatch, caplog):  # noqa: F811
    config, files = installed
    files.status_dir.mkdir()

    def broken(*args):
        raise RuntimeError("boom")
    monkeypatch.setattr(scheduler_module, "status_tick", broken)
    s = scheduler(paths, config, lambda: T0)
    with caplog.at_level(logging.ERROR):
        s.minute()
    assert "status tick failed" in caplog.text
    assert s.store.app_state("brau-app").first_unsaved_change_at == T0  # the backup tick still ran


def test_every_repeats_until_cancelled():
    calls = []

    async def main():
        task = asyncio.create_task(_every(0.01, lambda: calls.append(1)))
        await asyncio.sleep(0.1)
        task.cancel()

    # its own thread: the browser tests keep an event loop running in this one
    worker = threading.Thread(target=asyncio.run, args=(main(),))
    worker.start()
    worker.join(timeout=5)
    assert len(calls) >= 3


def test_local_timezone(tmp_path):
    berlin = ZoneInfo("Europe/Berlin")
    [source] = [p for p in (Path(d) / "Europe" / "Berlin" for d in TZPATH) if p.is_file()][:1]
    zone_file = tmp_path / "localtime"
    zone_file.write_bytes(source.read_bytes())
    zone = local_timezone(zone_file)
    summer = datetime(2026, 7, 1, 12, tzinfo=UTC)
    assert summer.astimezone(zone).utcoffset() == summer.astimezone(berlin).utcoffset()
    assert local_timezone(tmp_path / "missing") is UTC



def test_minute_backs_up_the_config(paths, installed):  # noqa: F811
    config, files = installed
    files.status_dir.mkdir()
    s = scheduler(paths, config, lambda: T0)
    s.store.put_app_config("brau-app", config.apps["brau-app"])  # writes config.json
    s.minute()
    assert s.config_backup.last_file == "20261221T120000Z_config.json"
