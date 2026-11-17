"""Run selective layout qualification in the pinned CPU image with existing read-only models."""
import argparse
from pathlib import Path
import re
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[2]
CPU_IMAGE = 'sha256:5d403422ca9aa52026eb2777d8ae5a1eb5a549cdfb6ecf59a5ab83fbb6c88550'


def main():
    """Create only a bounded disposable CPU client with two explicit networks and offline models."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--instance',required=True)
    parser.add_argument('--password-file',type=Path,required=True)
    parser.add_argument('--storage-network',required=True)
    parser.add_argument('--storage-credential-file',type=Path,required=True)
    parser.add_argument('--storage-endpoint',required=True)
    parser.add_argument('--storage-bucket',required=True)
    parser.add_argument('--models-root',type=Path,required=True)
    parser.add_argument('--models-manifest',type=Path,required=True)
    parser.add_argument('command',nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1]==['--'] else args.command
    if not re.fullmatch(r'[a-z0-9-]{1,80}',args.instance) or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}',args.storage_network) or not command:
        parser.error('Explicit isolated network configuration and command required')
    secrets = [args.password_file.resolve(),args.storage_credential_file.resolve()]
    models,manifest = args.models_root.resolve(),args.models_manifest.resolve()
    if (any(not path.is_file() or path.stat().st_mode&0o077 for path in secrets) or not models.is_dir()
            or not manifest.is_file() or not 0<manifest.stat().st_size<=65536):
        parser.error('Owner-only credentials and bounded existing offline models/manifest required')
    name,project = 'dentro-d31-client-'+uuid.uuid4().hex[:12],f'dentro-rebuild-b11-{args.instance}-iaia'
    create = ['docker','create','--name',name,'--pull','never','--platform','linux/arm64','--network',project+'_database',
        '--read-only','--cap-drop','ALL','--security-opt','no-new-privileges:true','--memory','2g','--cpus','1',
        '--pids-limit','120','--tmpfs','/tmp:size=128m','--mount',f'type=bind,src={ROOT},dst=/repo,readonly',
        '--mount',f'type=bind,src={secrets[0]},dst=/run/secrets/app_password,readonly',
        '--mount',f'type=bind,src={secrets[1]},dst=/run/secrets/public.json,readonly',
        '--mount',f'type=bind,src={models},dst=/models,readonly','--mount',f'type=bind,src={manifest},dst=/model-manifest.json,readonly',
        '-e',f'DATABASE_DSN=host={project}-db-1 port=5432 dbname=dentro_iaia user=dentro_iaia_app',
        '-e','DATABASE_PASSWORD_FILE=/run/secrets/app_password','-e','S3_PUBLIC_CREDENTIAL_FILE=/run/secrets/public.json',
        '-e','S3_PUBLIC_ENDPOINT='+args.storage_endpoint,'-e','S3_PUBLIC_BUCKET='+args.storage_bucket,
        '-e','LAYOUT_MODELS_ROOT=/models','-e','LAYOUT_MODELS_MANIFEST=/model-manifest.json',
        '-e','PYTHONDONTWRITEBYTECODE=1','--workdir','/repo','--entrypoint','python',CPU_IMAGE,*command]
    subprocess.run(create,check=True,capture_output=True,text=True,timeout=15)
    try:
        subprocess.run(['docker','network','connect',args.storage_network,name],check=True,timeout=15)
        return subprocess.run(['docker','start','-a',name],timeout=300).returncode
    finally:
        subprocess.run(['docker','stop','--time','1',name],capture_output=True,timeout=10)
        subprocess.run(['docker','rm',name],check=True,capture_output=True,timeout=10)


if __name__=='__main__':
    sys.exit(main())
