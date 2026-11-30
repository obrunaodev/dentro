"""Run every rebuild and tools test module against throwaway, migrated PostgreSQL databases.

Offline by design: images must already exist locally, the test network has no internet route,
and the repository is mounted read-only. Each test module gets fresh copies of the migrated
databases, so one module's rows cannot change another module's result.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[2]
# The iaia worker image is set on the host and not recorded in the repo. Until the service
# inventory names it, this local CPU image (Poppler, Tesseract por, Pillow, Docling, RapidOCR)
# is the closest stand-in; the report records which image actually ran.
DEFAULT_IMAGE = 'dentro-ingestion-v2-cpu:test'
POSTGRES_IMAGE = 'postgres:16-alpine'
# The live services use MinIO (dentro-preview23-public-storage); these are the local releases.
MINIO_IMAGE = 'quay.io/minio/minio:RELEASE.2025-04-22T22-12-26Z'
MC_IMAGE = 'quay.io/minio/mc:RELEASE.2025-04-16T18-13-26Z'
S3_HOST, S3_BUCKET = 'public-s3', 'dentro-test-official'
# Mirrors the worker PYTHONPATH in rebuild/automation/compose.yaml: the repository root only.
PYTHONPATH = '/src'
# These still import siblings by bare name: storage scripts run flat in their own containers (/work),
# and tools/ scripts are run by path until they move to ops/.
FLAT_PACKAGES = ('rebuild/storage', 'tools')
DATABASES = {'iaia': ('dentro_iaia', 'dentro_iaia_app'), 'vps': ('dentro_vps', 'dentro_vps_app'),
             'empty': ('dentro_empty', 'dentro_iaia_app')}
# Which database each opt-in test variable expects, from reading the tests that use it.
DSN_VARIABLES = {
    'DENTRO_TEST_OFFICIAL_ACT_DSN': 'iaia', 'DENTRO_TEST_DISCOVERY_DSN': 'iaia',
    'DENTRO_TEST_ARCHIVE_CATCHUP_DSN': 'iaia', 'DENTRO_TEST_CIGA_DSN': 'iaia',
    'DENTRO_TEST_SCOPE_DSN': 'iaia', 'DENTRO_TEST_FRESH_READER_CATALOG_DSN': 'iaia',
    'DENTRO_TEST_EDITION_AUTHORIZATION_DSN': 'iaia', 'DENTRO_TEST_SCOPE_VPS_DSN': 'vps',
    'DENTRO_TEST_EMPTY_PG_DSN': 'empty', 'DENTRO_TEST_INLABS_DSN': 'iaia'}
UNSET_FLAGS = ['DENTRO_TEST_COLLECTIVE_VPS', 'DENTRO_TEST_PACKAGED_RAPIDOCR', 'DENTRO_TEST_ENTRY']
VPS_PACKAGES = ('rebuild.accounts.', 'rebuild.app.')
MODULE_TIMEOUT = 600
SUMMARY = re.compile(r'^Ran (\d+) tests? in', re.M)
STATUS = re.compile(r'^(OK|FAILED)(?: \((.*)\))?\s*$', re.M)
EMPTY_COUNTS = {'tests': 0, 'failures': 0, 'errors': 0, 'skipped': 0}


def docker(*args, check=True, timeout=120):
    return subprocess.run(['docker', *args], check=check, capture_output=True, text=True, timeout=timeout)


def require_images(image):
    for name in (image, POSTGRES_IMAGE, MINIO_IMAGE, MC_IMAGE):
        if docker('image', 'inspect', name, check=False).returncode:
            raise SystemExit(f'Missing local image {name}; this runner never downloads images')


def create_network(network):
    # Docker's default address pools can be exhausted by networks left behind by other runs,
    # so pick an explicit private /24 and move on when it overlaps one in use.
    for _ in range(20):
        subnet = f'10.{secrets.randbelow(200) + 40}.{secrets.randbelow(256)}.0/24'
        if docker('network', 'create', '--internal', '--subnet', subnet, network, check=False).returncode == 0:
            return
    raise SystemExit('Could not find a free private subnet for the test network')


def psql(pg, statement):
    docker('exec', pg, 'psql', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c', statement)


def start_postgres(pg, network):
    docker('run', '-d', '--pull', 'never', '--name', pg, '--network', network, '--network-alias', 'pg',
           '--tmpfs', '/var/lib/postgresql/data', '-e', f'POSTGRES_PASSWORD={secrets.token_hex(16)}',
           POSTGRES_IMAGE)
    for _ in range(60):
        if docker('exec', pg, 'pg_isready', '-U', 'postgres', '-h', '127.0.0.1', check=False).returncode == 0:
            return
        time.sleep(1)
    raise SystemExit('PostgreSQL did not become ready')


def start_storage(network, minio, mc, secrets_dir):
    """Start MinIO with one bucket and write the credential file the storage client expects."""
    # evidence/storage.py accepts only hex keys of 24-64 characters in an owner-only file.
    access, secret = secrets.token_hex(12), secrets.token_hex(32)
    docker('run', '-d', '--pull', 'never', '--name', minio, '--network', network, '--network-alias', S3_HOST,
           '--tmpfs', '/data', '-e', f'MINIO_ROOT_USER={access}', '-e', f'MINIO_ROOT_PASSWORD={secret}',
           MINIO_IMAGE, 'server', '/data')
    docker('run', '-d', '--pull', 'never', '--name', mc, '--network', network, '--entrypoint', '/bin/sh',
           MC_IMAGE, '-c', 'sleep infinity')
    for _ in range(60):
        if docker('exec', mc, 'mc', 'alias', 'set', 't', f'http://{S3_HOST}:9000', access, secret,
                  check=False).returncode == 0:
            break
        time.sleep(1)
    else:
        raise SystemExit('MinIO did not become ready')
    docker('exec', mc, 'mc', 'mb', f't/{S3_BUCKET}')
    credential = Path(secrets_dir, 'public_storage')
    credential.write_text(json.dumps({'accessKey': access, 'secretKey': secret}))
    os.chmod(credential, 0o600)


def reset_bucket(mc):
    # MinIO intermittently refused both the delete and the recreate between modules (2026-11-28 runs,
    # modules 251 and 106); retry the pair briefly and keep its message if it keeps failing.
    for attempt in range(5):
        removed = docker('exec', mc, 'mc', 'rb', '--force', f't/{S3_BUCKET}', check=False)
        gone = removed.returncode == 0 or 'does not exist' in removed.stdout + removed.stderr
        made = docker('exec', mc, 'mc', 'mb', f't/{S3_BUCKET}', check=False) if gone else removed
        if made.returncode == 0:
            return
        time.sleep(attempt + 1)
    raise SystemExit(f'Could not reset the test bucket: {(made.stdout + made.stderr).strip()[-500:]}')


def create_databases(pg, passwords):
    for side in ('iaia', 'vps'):
        psql(pg, f"CREATE ROLE {DATABASES[side][1]} LOGIN PASSWORD '{passwords[side]}'")
    for database, owner in DATABASES.values():
        psql(pg, f'CREATE DATABASE {database} OWNER {owner}')


def freeze_templates(pg):
    """Keep the migrated databases as templates; every module starts from a copy."""
    for database, _ in DATABASES.values():
        psql(pg, f'ALTER DATABASE {database} RENAME TO {database}_template')


def reset_databases(pg):
    for database, owner in DATABASES.values():
        psql(pg, f'DROP DATABASE IF EXISTS {database} WITH (FORCE)')
        # A backend from the previous module can still be closing; PostgreSQL then refuses to
        # copy the template ("source database is being accessed by other users").
        for attempt in range(10):
            psql(pg, "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                     f"WHERE datname = '{database}_template' AND pid <> pg_backend_pid()")
            created = docker('exec', pg, 'psql', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c',
                             f'CREATE DATABASE {database} TEMPLATE {database}_template OWNER {owner}', check=False)
            if created.returncode == 0:
                break
            time.sleep(0.5 * (attempt + 1))
        else:
            raise SystemExit(f'Could not recreate {database}: {created.stderr.strip()}')


def runtime(image, network, secrets_dir, env, command, timeout, first_path=None):
    path = f'/src/{first_path}:{PYTHONPATH}' if first_path else PYTHONPATH
    flags = ['run', '--rm', '--pull', 'never', '--network', network, '--entrypoint', '',
             '-v', f'{REPO}:/src:ro', '-v', f'{secrets_dir}:/secrets:ro', '-w', '/src',
             '-e', f'PYTHONPATH={path}', '-e', 'PYTHONDONTWRITEBYTECODE=1']
    for key, value in env.items():
        flags += ['-e', f'{key}={value}']
    return docker(*flags, image, *command, check=False, timeout=timeout)


def side_env(side, passwords):
    """Settings the application code reads for its own authority (catalog/database.py, migrate.py)."""
    database, role = DATABASES[side]
    return {'DATABASE_DSN': f'host=pg port=5432 dbname={database} user={role}',
            'DATABASE_PASSWORD_FILE': f'/secrets/{side}', 'PGPASSWORD': passwords[side]}


def migrate(image, network, secrets_dir, passwords):
    for namespace, side in (('iaia', 'iaia'), ('app', 'vps')):
        result = runtime(image, network, secrets_dir, side_env(side, passwords),
                         ['python', 'rebuild/migrations/migrate.py', '--namespace', namespace], timeout=900)
        if result.returncode:
            raise SystemExit(f'{namespace} migrations failed:\n{result.stdout}{result.stderr}')
        print(result.stdout.strip(), flush=True)


def test_modules(only):
    paths = sorted(REPO.glob('rebuild/**/test_*.py')) + sorted(REPO.glob('tools/test_*.py'))
    modules = ['.'.join(p.relative_to(REPO).with_suffix('').parts) for p in paths if '__pycache__' not in p.parts]
    return [m for m in modules if not only or only in m]


def parse(output, returncode):
    """Read unittest's closing summary; output without one is an import or crash error."""
    ran, status = SUMMARY.search(output), list(STATUS.finditer(output))
    counts = dict(EMPTY_COUNTS, tests=int(ran[1]) if ran else 0)
    if status:
        for part in (status[-1][2] or '').split(','):
            key, _, value = part.strip().partition('=')
            if key in counts and value.isdigit():
                counts[key] = int(value)
    if not ran:
        return 'crashed', counts
    return ('passed' if status and status[-1][1] == 'OK' and returncode == 0 else 'failed'), counts


def own_directory(module):
    directory = '/'.join(module.split('.')[:-1])
    return directory if directory in FLAT_PACKAGES else None


def run_module(module, image, network, secrets_dir, env):
    started = time.monotonic()
    try:
        result = runtime(image, network, secrets_dir, env, ['python', '-m', 'unittest', module], MODULE_TIMEOUT,
                         first_path=own_directory(module))
        output = result.stdout + result.stderr
        outcome, counts = parse(output, result.returncode)
    except subprocess.TimeoutExpired:
        outcome, counts, output = 'timeout', dict(EMPTY_COUNTS), ''
    return {'module': module, 'outcome': outcome, **counts, 'seconds': round(time.monotonic() - started, 1),
            'tail': output[-1500:] if outcome != 'passed' else ''}


def run_all(modules, image, network, secrets_dir, pg, mc, passwords, extra):
    storage = {'S3_PUBLIC_ENDPOINT': f'http://{S3_HOST}:9000', 'S3_PUBLIC_BUCKET': S3_BUCKET,
               'S3_PUBLIC_CREDENTIAL_FILE': '/secrets/public_storage'}
    dsns = {var: 'host=pg port=5432 dbname={} user={} password={}'.format(
        DATABASES[side][0], DATABASES[side][1], passwords['vps' if side == 'vps' else 'iaia'])
        for var, side in DSN_VARIABLES.items()}
    results = []
    for index, module in enumerate(modules, 1):
        reset_databases(pg)
        reset_bucket(mc)
        side = 'vps' if module.startswith(VPS_PACKAGES) else 'iaia'
        env = {**dsns, **storage, **side_env(side, passwords), **extra}
        results.append(run_module(module, image, network, secrets_dir, env))
        print(f"[{index}/{len(modules)}] {results[-1]['outcome']:8} {module}", flush=True)
    return results


def head_commit():
    """Read HEAD from .git directly; the macOS git shim can fail inside subprocesses."""
    git = REPO / '.git'
    head = (git / 'HEAD').read_text().strip()
    if not head.startswith('ref: '):
        return head
    ref = head[5:]
    if (git / ref).exists():
        return (git / ref).read_text().strip()
    for line in (git / 'packed-refs').read_text().splitlines():
        if line.endswith(' ' + ref):
            return line.split()[0]
    raise ValueError(f'Cannot resolve {ref}')


def uncommitted_paths():
    result = subprocess.run(['git', '-C', str(REPO), 'status', '--porcelain'], capture_output=True, text=True)
    return len(result.stdout.splitlines()) if result.returncode == 0 else None


def report(results, started, image):
    totals = {key: sum(r[key] for r in results) for key in EMPTY_COUNTS}
    outcomes = {o: sum(r['outcome'] == o for r in results) for o in ('passed', 'failed', 'crashed', 'timeout')}
    return {'started_at': started, 'finished_at': datetime.now(timezone.utc).isoformat(),
            'commit': head_commit(), 'uncommitted_paths': uncommitted_paths(),
            'image': image, 'image_id': docker('image', 'inspect', image, '--format', '{{.Id}}').stdout.strip(),
            'postgres_image_id': docker('image', 'inspect', POSTGRES_IMAGE, '--format', '{{.Id}}').stdout.strip(),
            'modules': len(results), 'module_outcomes': outcomes, 'totals': totals,
            'unset_opt_in_flags': UNSET_FLAGS, 'results': results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='JSON report path (must not exist)')
    parser.add_argument('--image', default=DEFAULT_IMAGE, help='Local Python image to run tests in')
    parser.add_argument('--only', help='Run only modules whose name contains this text')
    parser.add_argument('--env', action='append', default=[], metavar='KEY=VALUE',
                        help='Extra variable for every test module, e.g. DENTRO_CATALOG_TEST_RUNTIME=/opt/catalog')
    args = parser.parse_args()
    if any(not item.partition('=')[0].isidentifier() or '=' not in item for item in args.env):
        parser.error('--env takes KEY=VALUE')
    extra = dict(item.split('=', 1) for item in args.env)
    if args.output.exists():
        raise SystemExit(f'{args.output} already exists')
    require_images(args.image)
    tag = secrets.token_hex(4)
    network, pg = f'dentro-tests-{tag}', f'dentro-tests-pg-{tag}'
    minio, mc = f'dentro-tests-s3-{tag}', f'dentro-tests-mc-{tag}'
    passwords = {side: secrets.token_hex(32) for side in ('iaia', 'vps')}
    started = datetime.now(timezone.utc).isoformat()
    with tempfile.TemporaryDirectory() as secrets_dir:
        for side, password in passwords.items():
            Path(secrets_dir, side).write_text(password)
            os.chmod(Path(secrets_dir, side), 0o644)
        try:
            create_network(network)
            start_postgres(pg, network)
            start_storage(network, minio, mc, secrets_dir)
            create_databases(pg, passwords)
            migrate(args.image, network, secrets_dir, passwords)
            freeze_templates(pg)
            results = run_all(test_modules(args.only), args.image, network, secrets_dir, pg, mc, passwords, extra)
        finally:
            for container in (pg, minio, mc):
                docker('rm', '-f', container, check=False)
            docker('network', 'rm', network, check=False)
    data = report(results, started, args.image)
    args.output.write_text(json.dumps(data, indent=1, ensure_ascii=False))
    print(json.dumps({k: data[k] for k in ('modules', 'module_outcomes', 'totals')}))
    return 0 if data['module_outcomes']['passed'] == data['modules'] else 1


if __name__ == '__main__':
    sys.exit(main())
