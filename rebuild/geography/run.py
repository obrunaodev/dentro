"""Run the iaia-only geography command using existing reviewed dependencies."""
import argparse
from pathlib import Path
import re
import subprocess
import sys
import tempfile

RUNTIME = 'sha256:4c0a730a069f4df9bbc09721a06a547dda8622788125c461687d3e45f0135be7'
REPO = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--password-file', type=Path, required=True)
    parser.add_argument('--instance', default='review20261116b')
    parser.add_argument('--snapshot', type=Path, help='Previously captured official input; no database fallback')
    parser.add_argument('--capture-to', type=Path, help='Retain the official input for independent replay')
    parser.add_argument('--verify', action='store_true', help='Run rollback-only real PostgreSQL regressions')
    args = parser.parse_args()
    secret = args.password_file.resolve()
    if not re.fullmatch('[a-z0-9][a-z0-9-]*', args.instance):
        parser.error('Invalid candidate instance')
    if not secret.is_file() or secret.stat().st_mode & 0o077:
        parser.error('An owner-only iaia application secret file is required')
    if args.snapshot and args.capture_to:
        parser.error('Choose an existing snapshot or a new capture destination')
    with tempfile.TemporaryDirectory(prefix='dentro-c11-') as temporary:
        snapshot = (args.snapshot or args.capture_to or Path(temporary) / 'ibge.json').resolve()
        if not args.snapshot:
            if snapshot.exists():
                parser.error('Capture destination must not already exist')
            subprocess.run([sys.executable, '-m', 'rebuild.geography.source', str(snapshot)], cwd=REPO, check=True, timeout=200)
        project = f'dentro-rebuild-b11-{args.instance}-iaia'
        command = ['docker', 'run', '--rm', '--pull', 'never', '--platform', 'linux/amd64',
                   '--network', project + '_database', '--read-only', '--cap-drop', 'ALL',
                   '--security-opt', 'no-new-privileges:true', '--memory', '384m', '--cpus', '1',
                   '--pids-limit', '64', '--tmpfs', '/tmp:size=16m',
                   '--mount', f'type=bind,src={REPO},dst=/workspace,readonly',
                   '--mount', f'type=bind,src={snapshot},dst=/input/ibge.json,readonly',
                   '--mount', f'type=bind,src={secret},dst=/run/secrets/app_password,readonly',
                   '-e', f'DATABASE_DSN=host={project}-db-1 port=5432 dbname=dentro_iaia user=dentro_iaia_app',
                   '-e', 'DATABASE_PASSWORD_FILE=/run/secrets/app_password', '-e', 'PYTHONDONTWRITEBYTECODE=1',
                   '--workdir', '/workspace', '--entrypoint', 'python', RUNTIME,
                   '-m', f'rebuild.geography.' + ('verify_runtime' if args.verify else 'sync'), '--snapshot', '/input/ibge.json']
        return subprocess.run(command, timeout=120).returncode


if __name__ == '__main__':
    sys.exit(main())
