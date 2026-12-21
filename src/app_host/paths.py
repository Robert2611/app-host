"""Where app-host keeps its files on the VM. Tests pass their own folders."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Paths:
    state_dir: Path = Path("/var/lib/app-host")
    etc_dir: Path = Path("/etc/app-host")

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
