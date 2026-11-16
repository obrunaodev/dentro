#!/usr/bin/env python3
"""Manage isolated B1.1 PostgreSQL candidates without host ports or shared volumes."""
import argparse
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = Path(__file__).with_name("compose.yaml")
SIDES = ("vps", "iaia")
CONFIG_KEYS = {"DB_NAME", "APP_ROLE", "ADMIN_PASSWORD_FILE", "APP_PASSWORD_FILE"}


def private_directory(directory):
    """Validate a private external directory before reading credential material."""
    directory = Path(directory).absolute()
    if not re.fullmatch(r"/[a-zA-Z0-9_./-]+", str(directory)):
        raise ValueError("Private directory path requires letters, digits, slash, dot, underscore or hyphen")
    if directory.is_symlink() or directory.resolve().is_relative_to(ROOT):
        raise ValueError("Private configuration must be outside the repository without symlinks")
    if (not directory.is_dir() or stat.S_IMODE(directory.stat().st_mode) != 0o700
            or directory.stat().st_uid != os.getuid()):
        raise ValueError("Private directory must exist with mode 0700")
    return directory


def private_file(path):
    """Read a regular owner-only configuration file without exposing its value."""
    if path.is_symlink() or not path.is_file():
        raise ValueError("Private configuration file is missing or is a symlink")
    if stat.S_IMODE(path.stat().st_mode) != 0o600 or path.stat().st_uid != os.getuid():
        raise ValueError("Private configuration files require owner-only mode 0600")
    return path.read_text()


def initialize(directory):
    """Create fresh independent secrets; never overwrite existing configuration."""
    directory = Path(directory).absolute()
    if directory.resolve().is_relative_to(ROOT) or directory.is_symlink():
        raise ValueError("Private configuration must be outside the repository")
    if not re.fullmatch(r"/[a-zA-Z0-9_./-]+", str(directory)):
        raise ValueError("Private directory path requires letters, digits, slash, dot, underscore or hyphen")
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    for side in SIDES:
        target = directory / side
        target.mkdir(mode=0o700)
        for name in ("admin_password", "app_password"):
            with open(target / name, "x", opener=lambda p, f: os.open(p, f, 0o600)) as stream:
                stream.write(secrets.token_hex(32) + "\n")
        config = (f"DB_NAME=dentro_{side}\nAPP_ROLE=dentro_{side}_app\n"
                  f"ADMIN_PASSWORD_FILE={target / 'admin_password'}\n"
                  f"APP_PASSWORD_FILE={target / 'app_password'}\n")
        with open(target / "compose.env", "x", opener=lambda p, f: os.open(p, f, 0o600)) as stream:
            stream.write(config)


def configuration(directory, side):
    """Reject incomplete, altered or shared secret references before Compose starts."""
    if side not in SIDES:
        raise ValueError("Unknown database side")
    directory = private_directory(directory)
    target = private_directory(directory / side)
    rows = private_file(target / "compose.env").splitlines()
    if any("=" not in row for row in rows):
        raise ValueError("Malformed configuration")
    values = dict(row.split("=", 1) for row in rows)
    if len(rows) != len(CONFIG_KEYS) or set(values) != CONFIG_KEYS:
        raise ValueError("Configuration requires exactly four database settings")
    if values["DB_NAME"] != f"dentro_{side}" or values["APP_ROLE"] != f"dentro_{side}_app":
        raise ValueError("Database identity does not match its side")
    passwords = []
    for key, name in (("ADMIN_PASSWORD_FILE", "admin_password"), ("APP_PASSWORD_FILE", "app_password")):
        if values[key] != str(target / name):
            raise ValueError("Secret reference must belong to this database side")
        password = private_file(target / name).strip()
        if not re.fullmatch(r"[a-f0-9]{64}", password):
            raise ValueError("Invalid secret format")
        passwords.append(password)
    if len(set(passwords)) != 2:
        raise ValueError("Application and administrator secrets must differ")
    return target / "compose.env"


def compose_command(directory, side, instance):
    """Return an explicit isolated Compose command with validated configuration."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", instance):
        raise ValueError("Instance must contain 1–32 lowercase letters, digits or hyphens")
    env_file = configuration(directory, side)
    return ["docker", "compose", "--project-name", f"dentro-rebuild-b11-{instance}-{side}",
            "--env-file", str(env_file), "--file", str(COMPOSE)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "config", "up", "stop", "status"))
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--side", choices=SIDES)
    parser.add_argument("--instance", default="local")
    args = parser.parse_args()
    try:
        if args.action == "init":
            initialize(args.directory)
            print("Created private configuration for vps and iaia")
            return
        if args.side is None:
            raise ValueError("--side is required")
        command = compose_command(args.directory, args.side, args.instance)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    actions = {"config": ["config", "--quiet"], "up": ["up", "-d", "--wait", "--wait-timeout", "90"],
               "stop": ["stop"], "status": ["ps"]}
    environment = {key: value for key, value in os.environ.items() if key not in CONFIG_KEYS}
    subprocess.run(command + actions[args.action], env=environment, check=True)


if __name__ == "__main__":
    main()
