import base64
import io
import subprocess
import sys

import pytest
from starlette.datastructures import Headers

from app_host import auth
from app_host.auth import (
    basic_credentials,
    check_login,
    hash_password,
    origin_allowed,
    verify_password,
)

FAST = 2**10


def basic(user, password):
    return Headers({"authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()})


def test_hash_and_verify():
    stored = hash_password("geheim123", n=FAST)
    assert stored.startswith(f"scrypt${FAST}$8$1$")
    assert verify_password("geheim123", stored)
    assert not verify_password("geheim124", stored)
    assert hash_password("geheim123", n=FAST) != stored  # new salt every time


def test_default_cost():
    assert hash_password("x").split("$")[1] == str(2**15)


@pytest.mark.parametrize("stored", ["", "plain", "bcrypt$1$2$3$a$b", "scrypt$x$8$1$AAAA$AAAA", "scrypt$1024$8$1$!!$AAAA"])
def test_unreadable_hash_never_matches(stored):
    assert not verify_password("anything", stored)


def test_basic_credentials():
    assert basic_credentials(basic("admin", "a:b")) == ("admin", "a:b")
    assert basic_credentials(Headers({})) is None
    assert basic_credentials(Headers({"authorization": "Bearer x"})) is None
    assert basic_credentials(Headers({"authorization": "Basic not-base64!"})) is None
    assert basic_credentials(Headers({"authorization": "Basic " + base64.b64encode(b"nocolon").decode()})) is None


def test_check_login():
    stored = hash_password("geheim123", n=FAST)
    assert check_login(basic("admin", "geheim123"), "admin", stored)
    assert not check_login(basic("root", "geheim123"), "admin", stored)
    assert not check_login(basic("admin", "falsch"), "admin", stored)
    assert not check_login(Headers({}), "admin", stored)


@pytest.mark.parametrize(("method", "headers", "allowed"), [
    ("GET", {"host": "vm:8090"}, True),
    ("POST", {"host": "vm:8090", "origin": "http://vm:8090"}, True),
    ("PUT", {"host": "vm:8090", "origin": "http://vm:8090"}, True),
    ("POST", {"host": "vm:8090"}, False),
    ("POST", {"host": "vm:8090", "origin": "http://evil.example"}, False),
    ("DELETE", {"host": "vm:8090", "origin": "http://vm:8091"}, False),
    ("POST", {"host": "vm:8090", "origin": "null"}, False),
])
def test_origin(method, headers, allowed):
    assert origin_allowed(method, Headers(headers), "http") is allowed


def test_password_command(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO("geheim123\n"))
    auth.main()
    assert verify_password("geheim123", capsys.readouterr().out.strip())


def test_password_command_refuses_short_passwords():
    result = subprocess.run([sys.executable, "-c", "from app_host.auth import main; main()"],
                            input="kurz\n", capture_output=True, text=True, check=False)
    assert result.returncode != 0
    assert "mindestens 8 Zeichen" in result.stderr
