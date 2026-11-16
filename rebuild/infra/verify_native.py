#!/usr/bin/env python3
"""Compatibility-only PG fallback; does not satisfy the pinned Compose runtime gate."""
import argparse
import getpass
import json
import os
import re
from pathlib import Path
import socket
import subprocess

import manage
import verify_runtime


def checked(command, **kwargs):
    result = subprocess.run(command, text=True, capture_output=True, **kwargs)
    if result.returncode:
        # Commands contain no password values; retain native errors for diagnosis.
        raise RuntimeError(f"Native PostgreSQL command failed: {result.stderr.strip()}")
    return result


def start_cluster(path):
    checked(["pg_ctl", "-D", str(path), "-l", str(path.parent / "postgres.log"), "-w", "start"])


def initialize_clusters(directory, root):
    """Bootstrap two fresh native clusters using the same SQL and application HBA."""
    if root.resolve().is_relative_to(manage.ROOT) or root.is_symlink():
        raise ValueError("Native runtime directory must be outside the repository")
    if not re.fullmatch(r"/[a-zA-Z0-9_./-]+", str(root)):
        raise ValueError("Native runtime directory requires a portable path without spaces or shell characters")
    root.mkdir(mode=0o700, parents=False, exist_ok=False)
    ports = {}
    bootstrap = Path(__file__).with_name("bootstrap.sh").read_text()
    hba = Path(__file__).with_name("pg_hba.conf").read_text()
    for side in manage.SIDES:
        manage.configuration(directory, side)
        target = root / side
        target.mkdir(mode=0o700)
        data = target / "pgdata"
        checked(["initdb", "-D", str(data), "-U", "postgres", "--auth-local=peer", "--auth-host=scram-sha-256", "--data-checksums"])
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            ports[side] = probe.getsockname()[1]
        (data / "pg_hba.conf").write_text(hba.replace("local all postgres peer", "local all postgres peer map=b11_local"))
        (data / "pg_ident.conf").write_text(f"b11_local {getpass.getuser()} postgres\n")
        with (data / "postgresql.conf").open("a") as config:
            config.write(f"\nlisten_addresses='127.0.0.1'\nport={ports[side]}\nunix_socket_directories='{target}'\nshared_buffers='16MB'\nmax_connections=20\n")
        start_cluster(data)
        environment = os.environ | {"PGHOST": str(target), "PGPORT": str(ports[side]),
                                    "POSTGRES_DB": f"dentro_{side}", "APP_ROLE": f"dentro_{side}_app",
                                    "APP_PASSWORD_FILE": str(directory / side / "app_password")}
        checked(["createdb", "-U", "postgres", f"dentro_{side}"], env=environment)
        # Same script and SQL as Compose; only the secret mount path differs.
        checked(["sh", "-eu"], input=bootstrap, env=environment)
    (root / "ports.json").write_text(json.dumps(ports) + "\n")
    return ports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("action", choices=("init", "verify", "restart", "stop"))
    args = parser.parse_args()
    if args.action == "init":
        ports = initialize_clusters(args.directory, args.root)
        print(f"Native PG compatibility clusters initialized; ports manifest: {args.root / 'ports.json'}")
    else:
        manage.private_directory(args.root)
        ports = json.loads((args.root / "ports.json").read_text())
    if args.action in ("init", "verify"):
        verify_runtime.verify(args.directory, "native", native=ports)
    if args.action in ("restart", "stop"):
        for side in manage.SIDES:
            data = args.root / side / "pgdata"
            checked(["pg_ctl", "-D", str(data), "-w", "stop", "-m", "fast"])
            if args.action == "restart":
                start_cluster(data)
        if args.action == "restart":
            verify_runtime.check_fixture(args.directory, "native", native=ports)


if __name__ == "__main__":
    main()
