"""Run event qualification against the existing isolated iaia candidate."""
import argparse
from pathlib import Path
import re
import subprocess
from rebuild.institutions.run import RUNTIME
from rebuild.institutions.source import decode

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('assess', 'import', 'report', 'verify'))
    parser.add_argument('--password-file', type=Path, required=True)
    parser.add_argument('--instance', default='review20261116b')
    parser.add_argument('--policy', type=Path, default=ROOT / 'rebuild/events/trf6_policy.json')
    parser.add_argument('--evidence', type=Path, default=ROOT / 'docs/verification/dentro-rebuild/evidence/c41-event-route')
    args = parser.parse_args()
    secret = args.password_file.resolve()
    if not re.fullmatch('[a-z0-9][a-z0-9-]*', args.instance) or not secret.is_file() or secret.stat().st_mode & 0o077:
        parser.error('Named isolated instance and owner-only iaia secret required')
    try:
        policy = args.policy.resolve().relative_to(ROOT)
        evidence = args.evidence.resolve().relative_to(ROOT)
    except ValueError:
        parser.error('Policy and retained evidence must be inside this repository')
    if not args.policy.is_file() or not args.evidence.is_dir():
        parser.error('Existing event policy and evidence directory required')
    project = f'dentro-rebuild-b11-{args.instance}-iaia'
    command = ['docker','run','--rm','--pull','never','--platform','linux/amd64','--network',project+'_database',
        '--read-only','--cap-drop','ALL','--security-opt','no-new-privileges:true','--memory','384m','--cpus','1',
        '--pids-limit','64','--tmpfs','/tmp:size=16m','--mount',f'type=bind,src={ROOT},dst=/workspace,readonly',
        '--mount',f'type=bind,src={secret},dst=/run/secrets/app_password,readonly',
        '-e',f'DATABASE_DSN=host={project}-db-1 port=5432 dbname=dentro_iaia user=dentro_iaia_app',
        '-e','DATABASE_PASSWORD_FILE=/run/secrets/app_password','--workdir','/workspace',
        '--entrypoint','python',RUNTIME,'-B']
    if args.action == 'verify':
        suites = (['rebuild.events.test_authorization']
                  if decode(args.policy.read_bytes()).get('qualification_kind') == 'authorization_without_banca'
                  else ['rebuild.events.test_events', 'rebuild.events.test_script_attachment'])
        command += ['-m', 'unittest', '-v', *suites]
    else:
        command += ['-m','rebuild.events.runner','--policy',str(policy), '--evidence',str(evidence),args.action]
    return subprocess.run(command, timeout=180).returncode


if __name__ == '__main__':
    raise SystemExit(main())
