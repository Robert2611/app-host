import pytest
from fastapi.testclient import TestClient

from app_host.auth import hash_password
from app_host.credentials import SecretsError
from app_host.main import build


def test_build_reads_secrets_and_config(paths):
    paths.secrets_file.write_text(f"APP_HOST_USER=robert\nAPP_HOST_PASSWORD_HASH={hash_password('geheim123', n=2**10)}\n")
    app = build(paths, 8090)
    client = TestClient(app)  # without "with": the scheduler (real Docker) doesn't start
    assert client.get("/api/apps", auth=("robert", "geheim123")).json() == []
    assert client.get("/api/apps", auth=("admin", "geheim123")).status_code == 401


def test_build_without_secrets(paths):
    with pytest.raises(SecretsError):
        build(paths, 8090)
