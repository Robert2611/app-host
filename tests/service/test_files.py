import json
import os
import stat

import pytest

from app_host import files
from app_host.files import write_atomic, write_json_atomic


def leftovers(folder):
    return sorted(p.name for p in folder.iterdir() if p.name.endswith(".tmp"))


def test_writes_new_file(tmp_path):
    path = tmp_path / "a.json"
    write_json_atomic(path, {"b": 1, "a": "ä"})
    assert path.read_text("utf-8") == '{\n  "a": "ä",\n  "b": 1\n}\n'
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert leftovers(tmp_path) == []


def test_replaces_existing_file(tmp_path):
    path = tmp_path / "a.json"
    path.write_text("old", "utf-8")
    write_json_atomic(path, [1])
    assert json.loads(path.read_text("utf-8")) == [1]


def test_mode(tmp_path):
    path = tmp_path / "a"
    write_atomic(path, b"x", mode=0o640)
    assert stat.S_IMODE(path.stat().st_mode) == 0o640


def test_data_that_cant_be_serialized_leaves_the_old_file(tmp_path):
    path = tmp_path / "a.json"
    path.write_text("old", "utf-8")
    with pytest.raises(TypeError):
        write_json_atomic(path, {"x": object()})
    assert path.read_text("utf-8") == "old"
    assert leftovers(tmp_path) == []


@pytest.mark.parametrize("error", [OSError("disk full"), KeyboardInterrupt()])
def test_abort_while_writing_leaves_the_old_file(tmp_path, monkeypatch, error):
    path = tmp_path / "a.json"
    path.write_text("old", "utf-8")

    def fail(_fd):
        raise error

    # fsync runs after the new content was written to the temporary file
    monkeypatch.setattr(files.os, "fsync", fail)
    with pytest.raises(type(error)):
        write_json_atomic(path, {"new": True})
    assert path.read_text("utf-8") == "old"
    assert leftovers(tmp_path) == []


def test_abort_at_the_rename_leaves_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / "a.json"
    path.write_text("old", "utf-8")

    def fail(_src, _dst):
        raise OSError("power loss")

    monkeypatch.setattr(files.os, "replace", fail)
    with pytest.raises(OSError):
        write_json_atomic(path, {"new": True})
    assert path.read_text("utf-8") == "old"
    assert leftovers(tmp_path) == []


def test_crash_before_the_rename_leaves_the_old_file(tmp_path, monkeypatch):
    """A crash can't run cleanup code: the temporary file stays, the target
    is still the old one."""
    path = tmp_path / "a.json"
    path.write_text("old", "utf-8")

    class Crash(BaseException):
        pass

    def crash(_src, _dst):
        raise Crash

    monkeypatch.setattr(files.os, "replace", crash)
    monkeypatch.setattr(files.Path, "unlink", lambda *a, **k: None)  # the process is gone
    with pytest.raises(Crash):
        write_json_atomic(path, {"new": True})
    assert path.read_text("utf-8") == "old"
    [temp] = leftovers(tmp_path)
    assert json.loads((tmp_path / temp).read_text("utf-8")) == {"new": True}


def test_temporary_file_is_in_the_same_folder(tmp_path, monkeypatch):
    # a rename is only atomic within one file system
    seen = []
    real_replace = os.replace

    def spy(src, dst):
        seen.append(src)
        real_replace(src, dst)

    monkeypatch.setattr(files.os, "replace", spy)
    write_atomic(tmp_path / "a", b"x")
    assert seen[0].parent == tmp_path
