"""Run C2.1 import, report or rollback probes on the named isolated iaia candidate."""
import argparse
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'rebuild'))
from institutions.run import RUNTIME

DEFAULT_POLICY = ROOT / 'rebuild/publishers/tribunal_policy.json'
DEFAULT_PDF = ROOT / 'docs/verification/dentro-rebuild/evidence/c21-tribunal-diary-trace/dou-2025-07-31-section-3-page-212.pdf'


def default_policy_for(municipal_records):
    return ROOT / ('rebuild/publishers/municipal_policy.json' if municipal_records
                   else 'rebuild/publishers/tribunal_policy.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--password-file', type=Path, required=True)
    parser.add_argument('--instance', default='review20261116b')
    parser.add_argument('--policy', type=Path)
    parser.add_argument('--pdf', type=Path, default=DEFAULT_PDF)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--report', action='store_true')
    mode.add_argument('--verify', action='store_true')
    parser.add_argument('--municipal-records', action='store_true')
    parser.add_argument('--municipal-page-proofs', action='store_true')
    args = parser.parse_args()
    secret = args.password_file.resolve()
    if not re.fullmatch('[a-z0-9][a-z0-9-]*', args.instance):
        parser.error('Invalid candidate instance')
    if not secret.is_file() or secret.stat().st_mode & 0o077:
        parser.error('An owner-only iaia application secret file is required')
    policy, pdf = (args.policy or default_policy_for(args.municipal_records)).resolve(), args.pdf.resolve()
    try:
        policy_arg, pdf_arg = policy.relative_to(ROOT), pdf.relative_to(ROOT)
    except ValueError:
        parser.error('Policy and retained source page must be inside this workspace')
    if not policy.is_file() or (not args.verify and not args.report and not args.municipal_records and not pdf.is_file()):
        parser.error('Reviewed policy and retained source evidence are required')
    project = f'dentro-rebuild-b11-{args.instance}-iaia'
    if args.verify:
        script = 'verify_runtime.py'
    else:
        script = 'publisher.py'
    command = ['docker','run','--rm','--pull','never','--platform','linux/amd64','--network',project+'_database',
        '--read-only','--cap-drop','ALL','--security-opt','no-new-privileges:true','--memory','384m','--cpus','1',
        '--pids-limit','64','--tmpfs','/tmp:size=16m','--mount',f'type=bind,src={ROOT},dst=/workspace,readonly',
        '--mount',f'type=bind,src={secret},dst=/run/secrets/app_password,readonly',
        '-e',f'DATABASE_DSN=host={project}-db-1 port=5432 dbname=dentro_iaia user=dentro_iaia_app',
        '-e','DATABASE_PASSWORD_FILE=/run/secrets/app_password','--workdir','/workspace/rebuild/publishers',
        '--entrypoint','python',RUNTIME,'-B',script]
    if not args.verify:
        command.extend(['--policy','/workspace/'+str(policy_arg)])
        if args.report:
            command.append('--report')
            if args.municipal_records:
                command.append('--municipal-records')
                if args.municipal_page_proofs:
                    command.append('--municipal-page-proofs')
        elif args.municipal_page_proofs:
            command.extend(['--municipal-records','--municipal-page-proofs'])
        elif args.municipal_records:
            command.append('--municipal-records')
        else:
            command.extend(['--pdf','/workspace/'+str(pdf_arg)])
    elif args.municipal_records:
        command.append('--municipal-records')
    return subprocess.run(command,timeout=120).returncode


if __name__ == '__main__':
    raise SystemExit(main())
