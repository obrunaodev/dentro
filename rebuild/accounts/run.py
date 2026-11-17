"""Run F1 verification using the existing pinned runtime and only one VPS credential."""
import argparse
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from rebuild.migrations.run import RUNTIME


def main():
    """Mount one explicitly named isolated PG instance and an operator-trusted C1 capture."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--instance', required=True)
    parser.add_argument('--password-file', type=Path, required=True)
    parser.add_argument('--snapshot', type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r'[a-z0-9-]{1,80}', args.instance):
        parser.error('Invalid isolated instance')
    secret, snapshot = args.password_file.resolve(), args.snapshot.resolve()
    if not secret.is_file() or secret.stat().st_mode & 0o077:
        parser.error('An owner-only VPS application secret is required')
    if not snapshot.is_file() or snapshot.stat().st_size > 24 * 1024 * 1024:
        parser.error('A bounded reviewed C1 capture is required')
    project = f'dentro-rebuild-b11-{args.instance}-vps'
    command = ['docker', 'run', '--rm', '--pull', 'never', '--platform', 'linux/amd64',
               '--network', project + '_database', '--read-only', '--cap-drop', 'ALL',
               '--security-opt', 'no-new-privileges:true', '--memory', '256m', '--cpus', '1',
               '--pids-limit', '80', '--tmpfs', '/tmp:size=32m',
               '--mount', f'type=bind,src={ROOT},dst=/repo,readonly',
               '--mount', f'type=bind,src={secret},dst=/run/secrets/app_password,readonly',
               '--mount', f'type=bind,src={snapshot},dst=/snapshot.json,readonly',
               '-e', f'DATABASE_DSN=host={project}-db-1 port=5432 dbname=dentro_vps user=dentro_vps_app',
               '-e', 'DATABASE_PASSWORD_FILE=/run/secrets/app_password', '-e', 'PYTHONDONTWRITEBYTECODE=1',
               '--workdir', '/repo', '--entrypoint', 'python', RUNTIME,
               '-m', 'rebuild.accounts.verify', '/snapshot.json']
    return subprocess.run(command, timeout=180).returncode


if __name__ == '__main__':
    sys.exit(main())
