"""Refresh one directory, inspect accepted evidence, or test reconciliation in isolated iaia."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from rebuild.institutions.directory_capture import envelope, policies, read_packet, unpack
from rebuild.core.encoding import canonical
from rebuild.institutions.run import REPO, RUNTIME


def bounded_capture(policy, work, destination):
    """Keep a timed-out network process from erasing the last known health signal."""
    if destination.exists():
        raise FileExistsError('Capture destination already exists')
    started = datetime.now(timezone.utc)
    scratch = work/'network-capture.json'
    try:
        subprocess.run([sys.executable,'-B','-m','rebuild.institutions.directory_capture','--scope',policy['key'],str(scratch)],
                       cwd=REPO,check=True,timeout=45)
    except subprocess.TimeoutExpired:
        packet = {**envelope(policy,started),'outcome':'capture_timeout','retrieved_at':datetime.now(timezone.utc).isoformat()}
    else:
        packet = read_packet(scratch)
    unpack(packet,policy)
    with destination.open('xb') as output:
        output.write(canonical(packet))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    rules = policies()
    parser.add_argument('--scope', choices=rules)
    parser.add_argument('--password-file', required=True, type=Path)
    parser.add_argument('--instance', default='review20261116b')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--report', action='store_true')
    mode.add_argument('--verify', action='store_true')
    mode.add_argument('--snapshot', type=Path)
    mode.add_argument('--capture-to', type=Path)
    parser.add_argument('--members', action='store_true')
    parser.add_argument('--history', type=int, default=0)
    args = parser.parse_args()
    secret = args.password_file.resolve()
    if (not secret.is_file() or secret.stat().st_mode & 0o077
            or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,62}', args.instance)):
        parser.error('Isolated instance and owner-only iaia application secret required')
    if ((args.members or args.history) and not args.report or not 0 <= args.history <= 100
            or not (args.scope or args.report or args.verify)):
        parser.error('Refresh needs a scope; members/history belong to a report')
    project = f'dentro-rebuild-b11-{args.instance}-iaia'
    with tempfile.TemporaryDirectory(prefix='dentro-c13-') as temp:
        mounts = [f'type=bind,src={REPO},dst=/workspace,readonly',
                  f'type=bind,src={secret},dst=/run/secrets/app_password,readonly']
        flags = ['--scope',args.scope] if args.scope else []
        if args.report:
            flags += ['--report','--history',str(args.history)] + (['--members'] if args.members else [])
        elif args.verify:
            flags += ['--verify']
        else:
            path = (args.snapshot or args.capture_to or Path(temp)/'capture.json').resolve()
            if not args.snapshot:
                if path.exists():
                    parser.error('Capture destination already exists')
                bounded_capture(rules[args.scope],Path(temp),path)
            if not path.is_file():
                parser.error('Missing capture file')
            mounts.append(f'type=bind,src={path},dst=/input/capture.json,readonly')
            flags += ['--snapshot','/input/capture.json']
        command = ['docker','run','--rm','--pull','never','--platform','linux/amd64','--network',project+'_database',
                   '--read-only','--cap-drop','ALL','--security-opt','no-new-privileges:true','--memory','384m',
                   '--cpus','1','--pids-limit','64','--tmpfs','/tmp:size=16m']
        for mount in mounts:
            command += ['--mount',mount]
        command += ['-e',f'DATABASE_DSN=host={project}-db-1 port=5432 dbname=dentro_iaia user=dentro_iaia_app',
                    '-e','DATABASE_PASSWORD_FILE=/run/secrets/app_password','-e','PYTHONDONTWRITEBYTECODE=1',
                    '--workdir','/workspace','--entrypoint','python',RUNTIME,'-m','rebuild.institutions.directory_store',*flags]
        return subprocess.run(command,timeout=120).returncode


if __name__ == '__main__':
    sys.exit(main())
