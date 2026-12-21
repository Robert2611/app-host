"""app-host-validate: check an app.yaml in the CI of an app, before release."""

import argparse
import sys
from pathlib import Path

from .description import DescriptionError, load_description


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="app-host-validate",
        description="Check an app-host description file (app.yaml).",
    )
    parser.add_argument("file", type=Path, help="path to app.yaml")
    args = parser.parse_args(argv)
    try:
        description = load_description(args.file)
    except DescriptionError as e:
        print(f"{args.file}: invalid", file=sys.stderr)
        for issue in e.issues:
            print(f"  {issue}", file=sys.stderr)
        return 1
    print(f"{args.file}: ok ({description.name}, format version {description.format_version})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
