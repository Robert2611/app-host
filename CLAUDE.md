# app-host

Manages self-hosted Docker apps on a Debian 13 VM: installs them, updates them
from their GitHub releases and backs up their SQLite databases to a NAS share.
Runs directly as a systemd service, not as a container, with a web UI on port 8090.

- `specification.md`: requirements (German). What app-host must do.
- `architecture.md`: how it does it (German). Directories, formats, flows.
- `plan.md`: implementation steps (German). Read it when picking up work; tick
  off items and steps when they are done, in the same commit.

## Layout

- `src/app_host/`: the service (package `app-host`)
- `client/app_host_client/`: shared code for the apps (package `app-host-client`,
  its own wheel, no dependency on the service or FastAPI)
- `schemas/`: JSON Schemas of `app.yaml` and `status.json`, the contract with the apps
- `tests/`: pytest suite for both packages

## Development

```bash
python3.13 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]" -e client
python -m pytest -q
```

Python 3.13 only (the Python of Debian 13). Both packages take their version from
git with setuptools-scm, so both wheels of a release carry the same version.
A tag `v<x.y.z>` is a release.

## Conventions

- Code, comments, file, field and command names are in English. Only text shown
  in the UI is German.
- Commit messages use Conventional Commits in English (`feat:`, `fix:`,
  `refactor:`, `docs:`, `chore:`, `ci:`, `test:`).
- Every step of `plan.md` ends with green CI. A new kind of check goes into
  `.github/workflows/ci.yml`.
- Changing a format in `schemas/` is a contract change: bump its
  `format_version` and keep writing the old status format (see `architecture.md`).
- Docker commands are always argument lists, never shell strings. Values from
  images, tags or logs are rendered as text in the UI, never as HTML.
