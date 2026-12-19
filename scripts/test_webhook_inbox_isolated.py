"""Run named local tests with synthetic settings and non-loopback networking blocked."""

import argparse
import os
import secrets
import shutil
import subprocess  # nosec B404
import sys
import tempfile
from pathlib import Path

RUNNER = r"""
import ipaddress
import sys
def local(host):
    if host == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
def guard(name, args):
    if name == 'socket.getaddrinfo' and not local(args[0]):
        raise RuntimeError('External DNS blocked in isolated tests')
    if name == 'socket.connect':
        address = args[1]
        if isinstance(address, tuple) and not local(address[0]):
            raise RuntimeError('External connection blocked in isolated tests')
    if name == 'socket.sendto':
        raise RuntimeError('Datagram networking blocked in isolated tests')
sys.addaudithook(guard)
import main
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
main.password_hash = PasswordHash((Argon2Hasher(time_cost=1, memory_cost=1024, parallelism=1),))
import pytest
raise SystemExit(pytest.main(sys.argv[1:]))
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tests", nargs="+")
    parser.add_argument("--postgres-bin", type=Path)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    targets = []
    for name in args.tests:
        path = (repo / name).resolve()
        if not path.is_relative_to(repo / "tests") or not path.exists():
            parser.error("Supply existing repository test paths only")
        targets.append(str(path))
    env = {
        k: os.environ[k]
        for k in ("PATH", "SystemRoot", "WINDIR", "TEMP", "TMP", "COMSPEC", "PATHEXT")
        if k in os.environ
    }
    test_secret_key = secrets.token_urlsafe(32)
    test_phone_auth_pepper = secrets.token_urlsafe(32)
    env.update(
        APP_ENV="test",
        TESTING="1",
        DATABASE_URL="sqlite://",
        RUN_MIGRATIONS_ON_STARTUP="0",
        ADMIN_BOOTSTRAP_ENABLED="0",
        SECRET_KEY=test_secret_key,
        PHONE_AUTH_PEPPER=test_phone_auth_pepper,
        FIREBASE_AUTH_ENABLED="0",
        FIRESTORE_COMMERCE_ENABLED="0",
        LLM_ENABLED="0",
        OMS_ENABLED="0",
        SMS_OTP_ENABLED="0",
        PUSH_OUTBOX_ENABLED="0",
        PUSH_DELIVERY_ENABLED="0",
        RAZORPAY_WEBHOOK_INBOX_ENABLED="0",
        RAZORPAY_WEBHOOK_WORKER_ENABLED="0",
        PYTHONPATH=str(repo),
        PYTHON_DOTENV_DISABLED="1",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        NO_PROXY="*",
    )
    if args.postgres_bin:
        if not (args.postgres_bin / ("initdb.exe" if os.name == "nt" else "initdb")).is_file():
            parser.error("Local PostgreSQL binaries not found")
        env.update(
            RUN_LOCAL_POSTGRES_TESTS="1", LOCAL_POSTGRES_BIN=str(args.postgres_bin.resolve())
        )
    # No inherited .env, service credentials, database URL or remote test target.
    working = Path(tempfile.mkdtemp(prefix="webhook-isolated-"))
    # Legacy migration tests load public source relative to cwd. Copy only Python
    # migration files, never a .env, backup, service setting or database file.
    migration_directory = working / "alembic" / "versions"
    migration_directory.mkdir(parents=True)
    for path in (repo / "alembic" / "versions").glob("*.py"):
        shutil.copy2(path, migration_directory / path.name)
    print("ISOLATED_TEST_DIRECTORY:", working, flush=True)
    # Fixed interpreter/runner, validated repository test paths, sanitized environment.
    completed = subprocess.run(  # nosec B603
        [
            sys.executable,
            "-c",
            RUNNER,
            *targets,
            "-q",
            "-x",
            "--tb=short",
            "--basetemp=" + str(working / "tmp"),
            "--junitxml=" + str(working / "results.xml"),
        ],
        cwd=working,
        env=env,
        timeout=1800,
        check=False,
    )
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
