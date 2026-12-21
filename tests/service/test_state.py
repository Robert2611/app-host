from datetime import UTC, datetime

import pytest

from app_host.state import AppState, FileStamp, State, load_state, save_state

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)


def test_missing_file_is_an_empty_state(paths):
    assert load_state(paths) == State()


def test_round_trip(paths):
    state = State(apps={"brau-app": AppState(
        first_unsaved_change_at=NOW,
        last_change_at=NOW,
        db_files={"brau.sqlite3": FileStamp(mtime_ns=1, size=4096), "brau.sqlite3-wal": FileStamp(mtime_ns=2, size=0)},
        last_backup_at=NOW,
        last_backup_sha256="ab" * 32,
        last_error="NAS nicht eingebunden",
        last_error_at=NOW,
    )})
    save_state(paths, state)
    assert load_state(paths) == state


@pytest.mark.parametrize("content", [b"{", b'{"apps": 1}', b"\xff"])
def test_broken_file_is_moved_aside(paths, content, caplog):
    paths.state_file.write_bytes(content)
    assert load_state(paths, now=NOW) == State()
    assert not paths.state_file.exists()
    assert (paths.state_dir / "state.json.broken-20261221T150000Z").read_bytes() == content
    assert "broken" in caplog.text


def test_abort_while_saving_keeps_the_old_state(paths, monkeypatch):
    from app_host import files

    old = State(apps={"brau-app": AppState(last_change_at=NOW)})
    save_state(paths, old)

    def fail(_fd):
        raise OSError("disk full")

    monkeypatch.setattr(files.os, "fsync", fail)
    with pytest.raises(OSError):
        save_state(paths, State())
    monkeypatch.undo()
    assert load_state(paths) == old
