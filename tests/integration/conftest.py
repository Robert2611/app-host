import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).parents[2]
TEST_APP = REPO / "tests" / "test-app"
TEST_APP_IMAGE = "ghcr.io/robert2611/app-host-test-app"


def pytest_collection_modifyitems(items):
    for item in items:
        if Path(item.fspath).is_relative_to(Path(__file__).parent):
            item.add_marker(pytest.mark.integration)


@pytest.fixture(scope="session")
def docker_daemon():
    """The integration tests need Docker. They fail instead of being skipped,
    so a CI job without Docker can't pass by running nothing."""
    if shutil.which("docker") is None:
        pytest.fail("docker is not installed")
    result = subprocess.run(["docker", "info"], capture_output=True, check=False)
    if result.returncode != 0:
        pytest.fail(f"Docker daemon not reachable: {result.stderr.decode(errors='replace').strip()}")


@pytest.fixture(scope="session")
def test_app_context(docker_daemon, tmp_path_factory) -> Path:
    """A copy of tests/test-app with wheels/: app-host-client of this
    checkout and its dependencies, so the image uses the client as it is
    and its build needs no network."""
    context = tmp_path_factory.mktemp("test-app")
    shutil.copytree(TEST_APP, context, dirs_exist_ok=True)
    subprocess.run([sys.executable, "-m", "pip", "wheel", "--quiet", "--wheel-dir", str(context / "wheels"),
                    str(REPO / "client")], check=True)
    return context


def build_test_app(context: Path, version: str) -> str:
    """The test app built locally as version. It is never pushed."""
    ref = f"{TEST_APP_IMAGE}:{version}"
    result = subprocess.run(["docker", "build", "--quiet", "--build-arg", f"TEST_APP_VERSION={version}",
                             "--tag", ref, str(context)], capture_output=True, check=False)
    if result.returncode != 0:
        pytest.fail(f"docker build failed:\n{result.stderr.decode(errors='replace')}")
    return ref


@pytest.fixture(scope="session")
def test_app_image(test_app_context) -> str:
    return build_test_app(test_app_context, "v1.0.0")


@pytest.fixture(scope="session")
def test_app_image_v2(test_app_context) -> str:
    """A second version to update to."""
    return build_test_app(test_app_context, "v1.1.0")
