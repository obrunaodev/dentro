#!/usr/bin/env python3
"""Run one migration command with only its authority's app credential."""
import argparse
from pathlib import Path
import subprocess
import sys

RUNTIME = 'sha256:088ccd1c558b4c72e255a3e8b548255f71a4561ab9207cabc29ec827821dd9d8'
ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--namespace', choices=('app', 'iaia'), required=True)
    parser.add_argument('--password-file', type=Path, required=True)
    parser.add_argument('--instance', default='review20261116b')
    parser.add_argument('--verify', action='store_true', help='Run additive runtime regression tests')
    args = parser.parse_args()
    if not args.instance or any(c not in 'abcdefghijklmnopqrstuvwxyz0123456789-' for c in args.instance):
        parser.error('Invalid candidate instance')
    secret = args.password_file.resolve()
    if not secret.is_file() or secret.stat().st_mode & 0o077:
        parser.error('An owner-only application secret file is required')
    side = 'vps' if args.namespace == 'app' else 'iaia'
    project = f'dentro-rebuild-b11-{args.instance}-{side}'
    script = 'verify_runtime.py' if args.verify else 'migrate.py'
    command = ['docker', 'run', '--rm', '--pull', 'never', '--platform', 'linux/amd64',
               '--network', project + '_database', '--read-only', '--cap-drop', 'ALL',
               '--security-opt', 'no-new-privileges:true', '--memory', '192m', '--cpus', '0.5',
               '--pids-limit', '64', '--tmpfs', '/tmp:size=8m',
               '--mount', f'type=bind,src={ROOT},dst=/migrations,readonly',
               '--mount', f'type=bind,src={secret},dst=/run/secrets/app_password,readonly',
               '-e', f'DATABASE_DSN=host={project}-db-1 port=5432 dbname=dentro_{side} user=dentro_{side}_app',
               '-e', 'DATABASE_PASSWORD_FILE=/run/secrets/app_password',
               '-e', 'PYTHONDONTWRITEBYTECODE=1', '--workdir', '/migrations',
               '--entrypoint', 'python', RUNTIME, script, '--namespace', args.namespace]
    return subprocess.run(command).returncode


if __name__ == '__main__':
    sys.exit(main())
