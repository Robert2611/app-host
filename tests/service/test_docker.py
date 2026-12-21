from pathlib import Path

import pytest

from app_host.commands import CommandError, run
from app_host.docker import ComposeProject, Docker, DockerCli

from .fakes import FakeDocker, FakeRunner, tar_of

PROJECT = ComposeProject("brau-app", Path("/var/lib/app-host/apps/brau-app/compose.yml"), Path("/var/lib/app-host/apps/brau-app/.env"))
COMPOSE = ("docker", "compose", "--project-name", "brau-app",
           "--file", "/var/lib/app-host/apps/brau-app/compose.yml",
           "--env-file", "/var/lib/app-host/apps/brau-app/.env")


def test_run_refuses_shell_strings():
    with pytest.raises(TypeError):
        run("docker ps")


def test_pull():
    runner = FakeRunner()
    DockerCli(runner).pull("ghcr.io/robert2611/brau-app:v1.0.0")
    assert runner.calls == [("docker", "pull", "ghcr.io/robert2611/brau-app:v1.0.0")]


def test_failing_command_raises_with_its_output():
    runner = FakeRunner()
    runner.answer(["docker", "pull"], returncode=1, stderr=b"manifest unknown")
    with pytest.raises(CommandError, match="manifest unknown") as error:
        DockerCli(runner).pull("ghcr.io/x/y:v9.9.9")
    assert error.value.result.returncode == 1


def test_image_digest_prefers_the_repo_digest():
    runner = FakeRunner()
    runner.answer(["docker", "image", "inspect"], b'["ghcr.io/x/y@sha256:abc"] sha256:local\n')
    assert DockerCli(runner).image_digest("ghcr.io/x/y:v1.0.0") == "ghcr.io/x/y@sha256:abc"


def test_image_digest_of_a_local_image():
    runner = FakeRunner()
    runner.answer(["docker", "image", "inspect"], b"[] sha256:local\n")
    assert DockerCli(runner).image_digest("x") == "sha256:local"


def test_read_files_from_image_and_remove_the_container():
    runner = FakeRunner()
    runner.answer(["docker", "create"], b"c0ffee\n")
    runner.answer(["docker", "cp", "c0ffee:/app-host/app.yaml"], tar_of("app.yaml", b"name: x\n"))
    runner.answer(["docker", "cp", "c0ffee:/app-host/compose.yml"], tar_of("compose.yml", b"services: {}\n"))
    files = DockerCli(runner).read_files("img:v1.0.0", ["/app-host/app.yaml", "/app-host/compose.yml"])
    assert files == {"/app-host/app.yaml": b"name: x\n", "/app-host/compose.yml": b"services: {}\n"}
    assert runner.calls[0] == ("docker", "create", "img:v1.0.0")
    assert runner.calls[-1] == ("docker", "rm", "--force", "c0ffee")


def test_read_files_removes_the_container_on_errors():
    runner = FakeRunner()
    runner.answer(["docker", "create"], b"c0ffee\n")
    runner.answer(["docker", "cp"], returncode=1, stderr=b"no such file")
    with pytest.raises(CommandError):
        DockerCli(runner).read_files("img:v1.0.0", ["/app-host/app.yaml"])
    assert runner.calls[-1] == ("docker", "rm", "--force", "c0ffee")


def test_compose_commands():
    runner = FakeRunner()
    docker = DockerCli(runner)
    docker.compose_up(PROJECT)
    docker.compose_down(PROJECT)
    docker.exec(PROJECT, ["python", "-m", "app.export"])
    assert runner.calls == [
        (*COMPOSE, "up", "--detach", "--remove-orphans"),
        (*COMPOSE, "down"),
        (*COMPOSE, "exec", "-T", "app", "python", "-m", "app.export"),
    ]


def test_exec_returns_failures_instead_of_raising():
    runner = FakeRunner()
    runner.answer([*COMPOSE, "exec"], returncode=2, stderr=b"boom")
    result = DockerCli(runner).exec(PROJECT, ["x"])
    assert not result.ok
    assert result.output == "boom"


@pytest.mark.parametrize(("stdout", "running"), [
    (b'{"Service":"app","State":"running"}\n', True),
    (b'{"Service":"app","State":"exited"}\n', False),
    (b"", False),
])
def test_is_running(stdout, running):
    runner = FakeRunner()
    runner.answer([*COMPOSE, "ps"], stdout)
    assert DockerCli(runner).is_running(PROJECT) is running


def test_fake_docker_matches_the_interface():
    docker: Docker = FakeDocker()
    assert not docker.is_running(PROJECT)
