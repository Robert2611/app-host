import httpx
import pytest

from app_host import self_update
from app_host.self_update import SelfUpdateError, is_newer, wheel_names

from .self_update_fakes import FakePip, github, keep, updater


def kept(paths):
    return sorted(p.name for p in paths.wheels_dir.iterdir()) if paths.wheels_dir.exists() else []


def test_wheel_names():
    assert wheel_names("1.2.0") == ["app_host-1.2.0-py3-none-any.whl", "app_host_client-1.2.0-py3-none-any.whl"]


@pytest.mark.parametrize(("version", "installed", "newer"), [
    ("1.1.0", "1.0.0", True),
    ("1.0.0", "1.0.0", False),
    ("1.0.0", "1.10.0", False),
    ("1.0.0", "0.1.dev27+g8891ca0", True),  # a development build
    ("1.0.0", None, True),
])
def test_is_newer(version, installed, newer):
    assert is_newer(version, installed) is newer


def test_latest_needs_both_wheels(paths):
    up = updater(paths, FakePip(), github(["1.2.0", "1.1.0"], missing_client={"1.2.0"}))
    assert up.latest().version == "v1.1.0"


def test_latest_without_releases(paths):
    with pytest.raises(SelfUpdateError, match="Kein Release"):
        updater(paths, FakePip(), github([])).latest()
    with pytest.raises(SelfUpdateError, match="ließen sich nicht abrufen"):
        updater(paths, FakePip(), github([], status=503)).latest()


def test_update(paths):
    keep(paths, "1.0.0")  # install.sh keeps the installed version's wheels
    keep(paths, "0.9.0")
    pip = FakePip("1.0.0")
    steps = []
    assert updater(paths, pip, github(["1.1.0", "1.0.0"])).update(steps.append) == "1.1.0"
    assert pip.installed == "1.1.0"
    # the old version and the new one are kept, older ones removed
    assert kept(paths) == ["1.0.0", "1.1.0"]
    assert (paths.wheels_dir / "1.1.0" / "app_host-1.1.0-py3-none-any.whl").read_bytes() == b"PK fake wheel"
    assert steps == ["Neueste Version wird gesucht", "Version 1.1.0 wird geladen",
                     "Version 1.1.0 wird installiert", "Probestart der neuen Version"]
    install, deps, check = pip.calls
    assert install[:3] == ("/opt/app-host/venv/bin/python", "-m", "pip")
    assert "--force-reinstall" in install and "--no-deps" in install
    assert "--force-reinstall" not in deps
    assert [a.rsplit("/", 1)[-1] for a in install if a.endswith(".whl")] == wheel_names("1.1.0")
    assert check == ("/opt/app-host/venv/bin/python", "-m", "app_host", "--check-start")


def test_update_when_newest(paths):
    with pytest.raises(SelfUpdateError, match="schon die neueste"):
        updater(paths, FakePip("1.1.0"), github(["1.1.0"])).update()


def test_update_of_an_editable_install(paths):
    pip = FakePip()
    with pytest.raises(SelfUpdateError, match="git"):
        updater(paths, pip, github(["1.1.0"]), editable=True).update()
    with pytest.raises(SelfUpdateError, match="git"):
        updater(paths, pip, github([]), editable=True).go_back()
    assert pip.calls == []


def test_new_version_does_not_start(paths):
    keep(paths, "1.0.0")
    pip = FakePip("1.0.0", broken={"1.1.0"})
    with pytest.raises(SelfUpdateError) as error:
        updater(paths, pip, github(["1.1.0"])).update()
    assert str(error.value) == ("Die Version startet nicht: check-start: brau-app: unknown key 'x'. "
                                "Version 1.0.0 wurde wieder installiert.")
    assert pip.installed == "1.0.0"
    assert kept(paths) == ["1.0.0"]  # never offered to go back to


def test_pip_fails(paths):
    keep(paths, "1.0.0")
    pip = FakePip("1.0.0", pip_fails={"1.1.0"})
    with pytest.raises(SelfUpdateError, match="ließ sich nicht installieren: ERROR: No matching.*1.0.0 wurde wieder"):
        updater(paths, pip, github(["1.1.0"])).update()
    assert pip.installed == "1.0.0"


def test_fails_without_a_kept_version(paths):
    pip = FakePip("1.0.0", broken={"1.1.0"})
    with pytest.raises(SelfUpdateError, match="Keine vorherige Version gespeichert: bitte install.sh"):
        updater(paths, pip, github(["1.1.0"])).update()


def test_download_fails(paths):
    def handler(request):
        if request.url.path.startswith("/download/"):
            raise httpx.ConnectError("down")
        return github(["1.1.0"])._transport.handle_request(request)

    pip = FakePip("1.0.0")
    with pytest.raises(SelfUpdateError, match="Download von app_host-1.1.0-py3-none-any.whl ist fehlgeschlagen: ConnectError"):
        updater(paths, pip, httpx.Client(transport=httpx.MockTransport(handler))).update()
    assert pip.calls == []
    assert list((paths.wheels_dir / "1.1.0").iterdir()) == []  # no partial file left


def test_go_back(paths):
    keep(paths, "1.0.0")
    keep(paths, "1.1.0")
    pip = FakePip("1.1.0")
    up = updater(paths, pip, github([]))
    assert up.previous().version == "1.0.0"
    assert up.go_back() == "1.0.0"
    assert pip.installed == "1.0.0"
    assert kept(paths) == ["1.0.0", "1.1.0"]
    assert up.previous().version == "1.1.0"  # and forward again


def test_go_back_without_a_kept_version(paths):
    keep(paths, "1.0.0")
    with pytest.raises(SelfUpdateError, match="Keine vorherige Version"):
        updater(paths, FakePip("1.0.0"), github([])).go_back()


def test_kept_versions_need_both_wheels(paths):
    keep(paths, "1.0.0")
    keep(paths, "1.2.0")
    (paths.wheels_dir / "1.2.0" / wheel_names("1.2.0")[1]).unlink()
    (paths.wheels_dir / "junk").mkdir()
    assert [k.version for k in updater(paths, FakePip("1.1.0"), github([])).kept_versions()] == ["1.0.0"]


def test_installed_version_of_this_checkout():
    assert self_update.installed_version()
    assert self_update.is_editable_install()  # tests run on pip install -e


def test_main_check(paths, monkeypatch, capsys):
    monkeypatch.setattr(self_update, "Paths", lambda: paths)
    client = github(["1.1.0"])
    monkeypatch.setattr(self_update.httpx, "Client", lambda: client)
    assert self_update.main(["--check"]) == 0
    out = capsys.readouterr().out
    assert "Newest release: v1.1.0" in out
    assert "Previous version: none" in out


def test_main_refuses_an_editable_install(paths, monkeypatch, capsys):
    monkeypatch.setattr(self_update, "Paths", lambda: paths)
    client = github(["99.0.0"])
    monkeypatch.setattr(self_update.httpx, "Client", lambda: client)
    assert self_update.main([]) == 1
    assert "git" in capsys.readouterr().err


def test_wheels_folder_not_writable(paths):
    paths.install_dir.mkdir()
    paths.wheels_dir.write_text("")  # a file, so mkdir fails like on a root-owned folder
    pip = FakePip("1.0.0")
    with pytest.raises(SelfUpdateError, match="ließ sich nicht anlegen.*install.sh"):
        updater(paths, pip, github(["1.1.0"])).update()
    assert pip.calls == []
