"""Write the install.sh of a release: deploy/install.sh with the systemd unit
put inside, so the one file is all a fresh VM needs.

    python deploy/build_install.py dist/install.sh
"""

import sys
from pathlib import Path

HERE = Path(__file__).parent
MARKER = "@@SERVICE_UNIT@@"


def build(target: Path) -> None:
    script = (HERE / "install.sh").read_text("utf-8")
    unit = (HERE / "app-host.service").read_text("utf-8").rstrip("\n")
    if script.count(MARKER) != 2 or "\nUNIT\n" in f"\n{unit}\n":
        sys.exit("install.sh or app-host.service changed: the unit can't be put inside")
    # the first marker is inside the heredoc, the second is the comparison
    target.write_text(script.replace(MARKER, unit, 1), "utf-8")
    target.chmod(0o755)


if __name__ == "__main__":
    build(Path(sys.argv[1]))
