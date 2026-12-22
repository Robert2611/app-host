"""The release install.sh carries the systemd unit inside (deploy/build_install.py)."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_release_install_sh(tmp_path):
    target = tmp_path / "install.sh"
    subprocess.run([sys.executable, ROOT / "deploy" / "build_install.py", target], check=True)
    script = target.read_text()
    unit = (ROOT / "deploy" / "app-host.service").read_text().rstrip("\n")
    assert f"unit=\"$(cat <<'UNIT'\n{unit}\nUNIT\n)\"" in script
    assert script.count("@@SERVICE_UNIT@@") == 1  # only the check for a checkout is left
    assert target.stat().st_mode & 0o111
    subprocess.run(["bash", "-n", target], check=True)


def test_service_unit():
    unit = (ROOT / "deploy" / "app-host.service").read_text()
    assert "Restart=always" in unit  # the self-update relies on it
    assert "User=app-host" in unit
    assert "ExecStart=/opt/app-host/venv/bin/app-host" in unit
