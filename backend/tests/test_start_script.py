"""The repo-root `start.py` that brings up the local demo. No Docker or Node is called."""

import importlib.util
import socket
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "start.py"


@pytest.fixture
def start(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    spec = importlib.util.spec_from_file_location("start_script", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "find", lambda program: program)
    monkeypatch.setattr(module, "ensure_docker", lambda docker: None)
    monkeypatch.setattr(module, "port_in_use", lambda port: False)
    monkeypatch.setattr(module, "run_frontend", lambda: None)
    return module


@pytest.fixture
def commands(start: ModuleType, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []

    def fake_run(command: Any, **_: Any) -> subprocess.CompletedProcess[str]:
        seen.append(" ".join(command))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(start.subprocess, "run", fake_run)
    return seen


def test_starts_the_backend_then_migrates_then_stops(
    start: ModuleType, commands: list[str]
) -> None:
    start.main([])
    assert commands == [
        "docker compose stop web",
        "docker compose up -d --wait --wait-timeout 180 postgres redis neo4j api worker",
        "docker compose exec -T api alembic upgrade head",
        "docker compose stop",
    ]


def test_flags(start: ModuleType, commands: list[str]) -> None:
    start.main(["--build", "--no-migrate", "--keep-backend"])
    assert commands == [
        "docker compose stop web",
        "docker compose up -d --wait --wait-timeout 180 --build postgres redis neo4j api worker",
    ]


def test_stop_only_stops(start: ModuleType, commands: list[str]) -> None:
    start.main(["--stop"])
    assert commands == ["docker compose stop"]


def test_a_busy_frontend_port_starts_nothing(
    start: ModuleType, commands: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(start, "port_in_use", lambda port: True)
    with pytest.raises(SystemExit, match="3000"):
        start.main([])
    assert commands == ["docker compose stop web"]


def test_port_in_use_sees_a_listener() -> None:
    spec = importlib.util.spec_from_file_location("start_script_port", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        assert module.port_in_use(server.getsockname()[1])
