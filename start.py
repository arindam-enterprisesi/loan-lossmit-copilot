"""Start the local demo: postgres, redis, api and worker in Docker, then the frontend.

    python start.py                 start everything; Ctrl+C stops it all
    python start.py --build         rebuild the backend image first (after dependency changes)
    python start.py --no-migrate    leave the database schema as it is
    python start.py --keep-backend  leave the containers running after Ctrl+C
    python start.py --stop          stop the containers

Standard library only, so any Python 3.10+ runs it.
"""

import argparse
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FRONTEND = ROOT / "frontend"
# The compose `web` service is a placeholder that would take port 3000 from the real frontend.
SERVICES = ["postgres", "redis", "neo4j", "api", "worker"]
FRONTEND_PORT = 3000


def say(message: str) -> None:
    print(f"\n==> {message}", flush=True)


def run(*command: str, cwd: Path = ROOT) -> None:
    subprocess.run(command, cwd=cwd, check=True)


def find(program: str) -> str:
    path = shutil.which(program)
    if path is None:
        sys.exit(f"'{program}' was not found on PATH. Install it and try again.")
    return path


def docker_is_up(docker: str) -> bool:
    return subprocess.run([docker, "info"], capture_output=True).returncode == 0


def ensure_docker(docker: str, timeout: int = 180) -> None:
    if docker_is_up(docker):
        return
    desktop = Path(os.environ.get("PROGRAMFILES", "C:/Program Files"))
    desktop = desktop / "Docker" / "Docker" / "Docker Desktop.exe"
    if not desktop.exists():
        sys.exit("Docker is not running. Start it and try again.")
    say("Starting Docker Desktop (this can take a minute or two)")
    subprocess.Popen([str(desktop)])
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(3)
        if docker_is_up(docker):
            return
    sys.exit(f"Docker did not start within {timeout} seconds.")


def port_in_use(port: int) -> bool:
    for host in ("127.0.0.1", "::1"):
        try:
            with socket.create_connection((host, port), timeout=0.5):
                return True
        except OSError:
            pass
    return False


def start_backend(docker: str, build: bool, migrate: bool) -> None:
    compose = (docker, "compose")
    say("Starting postgres, redis, api and worker")
    up = [*compose, "up", "-d", "--wait", "--wait-timeout", "180"]
    if build:
        up.append("--build")
    try:
        run(*up, *SERVICES)
    except subprocess.CalledProcessError:
        subprocess.run([*compose, "logs", "--tail", "40", "api", "worker"], cwd=ROOT)
        sys.exit("The backend did not start. The last log lines are above.")
    if migrate:
        say("Applying database migrations")
        run(*compose, "exec", "-T", "api", "alembic", "upgrade", "head")


def run_frontend() -> None:
    node = find("node")
    if not (FRONTEND / "node_modules").exists():
        say("Installing frontend packages (first run only)")
        run(find("npm"), "ci", cwd=FRONTEND)
    say(
        f"Frontend on http://localhost:{FRONTEND_PORT}, API on http://localhost:8000/docs. "
        "Ctrl+C to stop."
    )
    # node directly, not `npm run dev`: on Windows npm's batch file asks
    # "Terminate batch job (Y/N)?" on Ctrl+C.
    next_cli = FRONTEND / "node_modules" / "next" / "dist" / "bin" / "next"
    server = subprocess.Popen(
        [node, str(next_cli), "dev", "--port", str(FRONTEND_PORT)], cwd=FRONTEND
    )
    try:
        server.wait()
    except KeyboardInterrupt:
        # Ctrl+C reaches the frontend too; give it a moment to close.
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Start the local demo.")
    parser.add_argument("--build", action="store_true", help="rebuild the backend image")
    parser.add_argument("--no-migrate", action="store_true", help="skip database migrations")
    parser.add_argument("--keep-backend", action="store_true", help="leave containers running")
    parser.add_argument("--stop", action="store_true", help="stop the containers and exit")
    args = parser.parse_args(argv)

    docker = find("docker")
    if args.stop:
        run(docker, "compose", "stop")
        return

    ensure_docker(docker)
    # A placeholder left running by `make up` would hold the frontend's port.
    subprocess.run([docker, "compose", "stop", "web"], cwd=ROOT, capture_output=True)
    if port_in_use(FRONTEND_PORT):
        sys.exit(f"Port {FRONTEND_PORT} is already in use. Stop whatever is using it first.")

    try:
        start_backend(docker, build=args.build, migrate=not args.no_migrate)
        run_frontend()
    except KeyboardInterrupt:
        pass
    except subprocess.CalledProcessError as error:
        sys.exit(f"A step failed with exit code {error.returncode}; see the output above.")
    finally:
        if not args.keep_backend:
            say("Stopping the containers (the database is kept)")
            subprocess.run([docker, "compose", "stop"], cwd=ROOT)


if __name__ == "__main__":
    main()
