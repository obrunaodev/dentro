#!/usr/bin/env python3
"""Verify real candidate PostgreSQL isolation and durability; preserve all fixtures."""
import argparse
import os
from pathlib import Path
import subprocess

from rebuild.infra import manage


def sql(directory, side, instance, statement, *, role=None, database=None, password_side=None, native=None):
    """Execute SQL over TCP without placing credentials in command arguments."""
    role = f"dentro_{side}_app" if role is None else role
    database = f"dentro_{side}" if database is None else database
    password_side = side if password_side is None else password_side
    environment = os.environ.copy()
    environment["PGPASSWORD"] = (directory / password_side / "app_password").read_text().strip()
    connection = ["psql", "-X", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1",
                  "-U", role, "-d", database, "-Atqc", statement]
    if native is None:
        command = manage.compose_command(directory, side, instance) + ["exec", "-T", "-e", "PGPASSWORD", "db"] + connection
    else:
        command = connection + ["-p", str(native[side])]
    for key in manage.CONFIG_KEYS:
        environment.pop(key, None)
    return subprocess.run(command, env=environment, text=True, capture_output=True)


def require(result, success, label):
    """Expose only an assertion label, never SQL errors or credential material."""
    if (result.returncode == 0) != success:
        raise AssertionError(f"FAIL: {label} (exit {result.returncode})")
    print(f"PASS: {label}")
    return result.stdout.strip()


def verify_container(directory, side, instance):
    """Check actual PG16 execution and the wrapper's private RAM-backed files."""
    version = require(sql(directory, side, instance, "SHOW server_version_num"),
                      True, f"{side} server version")
    assert 160000 <= int(version) < 170000, "Candidate must execute PostgreSQL 16"
    command = manage.compose_command(directory, side, instance) + ["exec", "-T", "db", "sh", "-ec", '''
test "$(stat -c %a /docker-entrypoint-initdb.d/10-bootstrap.sh)" = 644
test "$(stat -c %a /run/dentro)" = 700
test "$(stat -c %a /run/dentro/app_password)" = 600
for path in /docker-entrypoint-initdb.d /run/dentro; do
    test "$(stat -f -c %T "$path")" = tmpfs
    test "$(stat -c %u "$path")" = "$(id -u postgres)"
done
for path in /docker-entrypoint-initdb.d/10-bootstrap.sh /run/dentro/app_password; do
    test "$(stat -c %u "$path")" = "$(id -u postgres)"
done
cmp /bootstrap-source.sh /docker-entrypoint-initdb.d/10-bootstrap.sh
cmp /run/secrets/app_password /run/dentro/app_password
''']
    environment = {key: value for key, value in os.environ.items() if key not in manage.CONFIG_KEYS}
    result = subprocess.run(command, env=environment, text=True, capture_output=True)
    require(result, True, f"{side} staged bootstrap and private tmpfs credential")


def verify(directory, instance, native=None):
    """Check both authorities using password-authenticated application connections."""
    for side in manage.SIDES:
        manage.configuration(directory, side)
        if native is None:
            verify_container(directory, side, instance)
        other = "iaia" if side == "vps" else "vps"
        run = lambda statement, **kwargs: sql(directory, side, instance, statement, native=native, **kwargs)
        identity = require(run("SELECT current_user || ':' || current_database()"), True, f"{side} own login")
        assert identity == f"dentro_{side}_app:dentro_{side}"
        flags = require(run("SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls FROM pg_roles WHERE rolname=current_user"), True, f"{side} role flags")
        assert flags == "f", "Application role has elevated privileges"
        require(run("SELECT 1", password_side=other), False, f"{side} rejects other password")
        require(run("SELECT 1", role=f"dentro_{other}_app", password_side=other), False, f"{side} rejects other identity")
        require(run("SELECT 1", database="postgres"), False, f"{side} denies maintenance database")
        require(run("SELECT 1", database="template1"), False, f"{side} denies template database")
        require(run("SELECT 1", database=f"dentro_{other}"), False, f"{side} denies other database")
        require(run("CREATE ROLE b11_forbidden"), False, f"{side} denies role creation")
        require(run("CREATE DATABASE b11_forbidden"), False, f"{side} denies database creation")
        require(run("CREATE TABLE IF NOT EXISTS public.b11_verification_fixture (id integer PRIMARY KEY, value text NOT NULL); INSERT INTO public.b11_verification_fixture VALUES (1, 'durable-candidate-only') ON CONFLICT (id) DO NOTHING"), True, f"{side} writes fixture")
    print("PASS: password isolation and least-privilege checks")


def check_fixture(directory, instance, native=None):
    """Verify durable fixture bytes after a candidate-only restart."""
    for side in manage.SIDES:
        if native is None:
            verify_container(directory, side, instance)
        result = sql(directory, side, instance, "SELECT id || ':' || value FROM public.b11_verification_fixture ORDER BY id", native=native)
        value = require(result, True, f"{side} fixture survives restart")
        assert value == "1:durable-candidate-only"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--instance", default="local")
    parser.add_argument("--after-restart", action="store_true")
    args = parser.parse_args()
    if args.after_restart:
        check_fixture(args.directory, args.instance)
    else:
        verify(args.directory, args.instance)


if __name__ == "__main__":
    main()
