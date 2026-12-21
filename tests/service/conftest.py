import pytest

from app_host.paths import Paths


@pytest.fixture
def paths(tmp_path) -> Paths:
    """Folders in tmp_path instead of /var/lib/app-host and /etc/app-host."""
    state_dir, etc_dir = tmp_path / "var", tmp_path / "etc"
    state_dir.mkdir()
    etc_dir.mkdir()
    return Paths(state_dir=state_dir, etc_dir=etc_dir)
