"""Where app-host keeps its files on the VM. Tests pass their own folders."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Paths:
    state_dir: Path = Path("/var/lib/app-host")
    etc_dir: Path = Path("/etc/app-host")
    # the NAS share, mounted by /etc/fstab
    nas_dir: Path = Path("/mnt/app-backup")
    # the program: venv/ and the kept wheels/ for the self-update
    install_dir: Path = Path("/opt/app-host")

    @property
    def wheels_dir(self) -> Path:
        return self.install_dir / "wheels"

    @property
    def config_file(self) -> Path:
        return self.state_dir / "config.json"

    @property
    def state_file(self) -> Path:
        return self.state_dir / "state.json"

    @property
    def secrets_file(self) -> Path:
        return self.etc_dir / "secrets.env"

    def app_dir(self, app_name: str) -> Path:
        return self.state_dir / "apps" / app_name

    def app_files(self, app_name: str) -> "AppFiles":
        return AppFiles(self.app_dir(app_name))

    def nas_app_dir(self, app_name: str) -> Path:
        return self.nas_dir / app_name


@dataclass(frozen=True)
class AppFiles:
    """The files of one app below /var/lib/app-host/apps/<app>/."""

    root: Path

    @property
    def description_file(self) -> Path:
        return self.root / "app.yaml"

    @property
    def compose_file(self) -> Path:
        return self.root / "compose.yml"

    @property
    def env_file(self) -> Path:
        return self.root / ".env"

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def status_dir(self) -> Path:
        return self.root / "status"

    @property
    def update_log(self) -> Path:
        return self.root / "last-update.log"
