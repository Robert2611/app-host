import shutil
import subprocess
from pathlib import Path

import pytest

TEST_APP = Path(__file__).parents[1] / "test-app"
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


def build_test_app(version: str) -> str:
    """The test app built locally as version. It is never pushed."""
    ref = f"{TEST_APP_IMAGE}:{version}"
    subprocess.run(["docker", "build", "--quiet", "--build-arg", f"TEST_APP_VERSION={version}",
                    "--tag", ref, str(TEST_APP)], check=True, capture_output=True)
    return ref


@pytest.fixture(scope="session")
def test_app_image(docker_daemon) -> str:
    return build_test_app("v1.0.0")


@pytest.fixture(scope="session")
def test_app_image_v2(docker_daemon) -> str:
    """A second version to update to."""
    return build_test_app("v1.1.0")
