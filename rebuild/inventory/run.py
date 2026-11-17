"""Run the operator report or rollback regressions on the isolated B1.1 iaia database."""
import argparse
from pathlib import Path
import re
import subprocess
from rebuild.institutions.run import RUNTIME
from rebuild.inventory.config import ROOT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('report', 'summary', 'verify'))
    parser.add_argument('--instance', default='review20261116b')
    parser.add_argument('--password-file', required=True, type=Path)
    parser.add_argument('--page-size', type=int, choices=range(1, 201), default=200, metavar='1..200')
    args = parser.parse_args()
    secret = args.password_file.resolve()
    if not re.fullmatch('[a-z0-9][a-z0-9-]*', args.instance) or not secret.is_file() or secret.stat().st_mode & 0o077:
        parser.error('Named isolated instance and owner-only iaia application password file required')
    project = f'dentro-rebuild-b11-{args.instance}-iaia'
    command = ['docker', 'run', '--rm', '--pull', 'never', '--platform', 'linux/amd64', '--network', project + '_database',
               '--read-only', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges:true', '--memory', '256m', '--cpus', '1',
               '--pids-limit', '64', '--tmpfs', '/tmp:size=8m', '--mount', f'type=bind,src={ROOT / "rebuild"},dst=/workspace/rebuild,readonly',
               '--mount', f'type=bind,src={ROOT / "docs/specs/dentro-rebuild/fixtures"},dst=/workspace/docs/specs/dentro-rebuild/fixtures,readonly',
               '--mount', f'type=bind,src={secret},dst=/run/secrets/app_password,readonly', '-e', 'DATABASE_PASSWORD_FILE=/run/secrets/app_password',
               '-e', f'DATABASE_DSN=host={project}-db-1 port=5432 dbname=dentro_iaia user=dentro_iaia_app',
               '--workdir', '/workspace', '--entrypoint', 'python', RUNTIME, '-B', '-m']
    if args.action == 'verify':
        command.extend(['unittest', '-v', 'rebuild.inventory.test_inventory'])
    else:
        command.extend(['rebuild.inventory.cli', args.action, '--page-size', str(args.page_size)])
    return subprocess.run(command, timeout=180).returncode


if __name__ == '__main__':
    raise SystemExit(main())
