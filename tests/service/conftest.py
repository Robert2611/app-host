import dataclasses

import pytest

from app_host.paths import Paths


@pytest.fixture
def paths(tmp_path) -> Paths:
    """Folders in tmp_path instead of /var/lib/app-host, /etc/app-host and
    /mnt/app-backup. Every path field is overridden, so a field added to
    Paths later can't reach the real system from a test."""
    folders = {field.name: tmp_path / field.name for field in dataclasses.fields(Paths)}
    for name in ("state_dir", "etc_dir"):
        folders[name].mkdir()
    return Paths(**folders)
