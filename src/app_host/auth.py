"""Access to the UI: HTTP Basic Auth against a scrypt hash, and a check of
the Origin header so another web page can't make the browser change
anything with the credentials it sends along by itself.

The hash has the form scrypt$<n>$<r>$<p>$<salt>$<hash> (salt and hash in
base64). `app-host-password` makes one for install.sh.
"""

import base64
import binascii
import hashlib
import hmac
import secrets
import sys
from getpass import getpass

from starlette.datastructures import Headers

SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
MAX_MEM = 64 * 1024 * 1024
CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def hash_password(password: str, n: int = SCRYPT_N, r: int = SCRYPT_R, p: int = SCRYPT_P) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=MAX_MEM)
    return "$".join(["scrypt", str(n), str(r), str(p), _b64(salt), _b64(digest)])


def verify_password(password: str, stored: str) -> bool:
    """False for a wrong password and for a hash it can't read."""
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest, validate=True)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt, validate=True),
                                n=int(n), r=int(r), p=int(p), maxmem=MAX_MEM, dklen=len(expected))
    except (ValueError, binascii.Error):
        return False
    return hmac.compare_digest(actual, expected)


def basic_credentials(headers: Headers) -> tuple[str, str] | None:
    value = headers.get("authorization", "")
    scheme, _, encoded = value.partition(" ")
    if scheme.lower() != "basic":
        return None
    try:
        user, sep, password = base64.b64decode(encoded, validate=True).decode("utf-8").partition(":")
    except (binascii.Error, UnicodeDecodeError):
        return None
    return (user, password) if sep else None


def check_login(headers: Headers, user: str, password_hash: str) -> bool:
    credentials = basic_credentials(headers)
    if credentials is None:
        return False
    # both checks always run, so the answer takes as long for a wrong user
    user_ok = hmac.compare_digest(credentials[0].encode("utf-8"), user.encode("utf-8"))
    password_ok = verify_password(credentials[1], password_hash)
    return user_ok and password_ok


def origin_allowed(method: str, headers: Headers, scheme: str) -> bool:
    """A changing request must come from a page of app-host itself: its
    Origin header must name the address the request was sent to. Browsers
    always send Origin with such requests; without it, the request is refused."""
    if method.upper() not in CHANGING_METHODS:
        return True
    origin = headers.get("origin")
    host = headers.get("host")
    return bool(origin and host) and origin == f"{scheme}://{host}"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def main() -> None:
    """app-host-password: read a password and print its hash for secrets.env."""
    if sys.stdin.isatty():
        password = getpass("Passwort: ")
        if password != getpass("Passwort wiederholen: "):
            sys.exit("Die Passwörter stimmen nicht überein.")
    else:
        password = sys.stdin.readline().rstrip("\n")
    if len(password) < 8:
        sys.exit("Das Passwort muss mindestens 8 Zeichen haben.")
    print(hash_password(password))
