import argparse
import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import time


def run(command, **options):
    return subprocess.run(command, check=True, **options)


def output(command):
    return subprocess.check_output(command, text=True)


def private(path, value):
    path.write_text(json.dumps(value, indent=2) if not isinstance(value, str) else value)
    path.chmod(0o600)


def inventory():
    ids = output(['docker', 'ps', '-aq']).split()
    return json.loads(output(['docker', 'inspect', *ids]))


def override_file(path, services):
    lines = ['services:']
    for service, config in services.items():
        lines.extend(['  ' + service + ':', '    image: ' + json.dumps(config['image']),
                      '    command: ' + json.dumps(config['command']),
                      '    environment: !override ' + json.dumps(config['environment'])])
        if 'family' in config:
            lines.extend(['    labels:', '      org.dentro.runtime-family: ' + json.dumps(config['family'])])
    private(path, '\n'.join(lines) + '\n')



def source_manifest(release):
    root = release / 'backend'
    if root.is_symlink() or not root.is_dir():
        raise ValueError('Release has no backend source tree')
    manifest = {}
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            raise ValueError('Release backend must not contain symlinks')
        if not path.is_file() or '__pycache__' in path.parts or path.suffix == '.pyc':
            continue
        manifest[path.relative_to(release).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    if not manifest:
        raise ValueError('Release source manifest is empty')
    return manifest



def tested_manifest(release, revision, supplied_sha):
    if not isinstance(supplied_sha, str) or re.fullmatch('[a-f0-9]{64}', supplied_sha) is None:
        raise ValueError('Prepare requires the independently supplied backend manifest SHA256')
    body = (release / 'backend-manifest.json').read_bytes()
    if hashlib.sha256(body).hexdigest() != supplied_sha:
        raise RuntimeError('Release backend manifest differs from its independently supplied SHA256')
    manifest = json.loads(body)
    if (not isinstance(manifest, dict) or set(manifest) != {'revision', 'files'} or manifest['revision'] != revision
            or not isinstance(manifest['files'], dict) or not manifest['files']
            or any(not isinstance(key, str) or not key.startswith('backend/') or '..' in Path(key).parts
                   or not isinstance(value, str) or re.fullmatch('[a-f0-9]{64}', value) is None
                   for key, value in manifest['files'].items())):
        raise ValueError('Invalid tested backend manifest')
    if source_manifest(release) != manifest['files']:
        raise RuntimeError('Arrived backend bytes differ from the tested Git revision manifest')
    return manifest['files']


def image_family(item):
    labels = item['Config'].get('Labels') or {}
    family = labels.get('org.dentro.runtime-family')
    if family is not None:
        if family not in ('runtime', 'documents', 'browser'):
            raise ValueError('Invalid explicit Dentro runtime family')
        return family
    image = item['Config']['Image']
    match = re.fullmatch(r'dentro-(runtime|documents|browser):[A-Za-z0-9_.-]+', image)
    return match[1] if match is not None else None


def _mounts(item):
    # Docker inspection emits identical mounts in nondeterministic array order.
    return sorted(item['Mounts'], key=lambda row: json.dumps(row, sort_keys=True))


def protected_configuration(item):
    return {**{key: item[key] for key in ('Image', 'Config', 'HostConfig')}, 'Mounts': _mounts(item)}


def require_protected_unchanged(before, after):
    if (after is None or protected_configuration(before) != protected_configuration(after)
            or any(before['State'].get(key) != after['State'].get(key) for key in ('Running', 'Paused', 'Restarting', 'Dead', 'Pid', 'Status', 'ExitCode'))):
        raise RuntimeError('Protected container configuration, state or PID changed: ' + before['Name'])


def activation_state():
    query = "SELECT json_build_object('routes',COALESCE((SELECT json_agg(t ORDER BY t.id) FROM (SELECT * FROM ingestion_routes) t),'[]'), 'jobs',(SELECT count(*) FROM worker_jobs WHERE kind LIKE 'ingestion_%'), 'workspaces',(SELECT count(*) FROM contest_workspaces WHERE payload::jsonb->>'ingestion_version'='2'))"
    return json.loads(output(['docker', 'exec', 'dentro-db-1', 'psql', '-U', 'dentro', '-d', 'dentro', '-Atc', query]))


def require_inactive(state):
    if (not isinstance(state, dict) or set(state) != {'routes', 'jobs', 'workspaces'}
            or not isinstance(state['routes'], list) or type(state['jobs']) is not int
            or type(state['workspaces']) is not int or state['jobs'] != 0 or state['workspaces'] != 0
            or any(not isinstance(route, dict) or route.get('mode') not in ('legacy', 'shadow', 'paused') for route in state['routes'])):
        raise RuntimeError('Compatibility deployment requires inactive v2 routes, jobs and workspaces')


def dependency_images(containers, services):
    images = {}
    for item in containers:
        labels = item['Config'].get('Labels') or {}
        if (not item['State']['Running'] or labels.get('com.docker.compose.service') not in services
                or labels.get('com.docker.compose.project') != 'dentro'):
            continue
        kind = image_family(item)
        if kind is None:
            continue
        if kind in images and images[kind] != item['Image']:
            raise RuntimeError('Nonuniform dependency image IDs: ' + kind)
        if re.fullmatch('sha256:[a-f0-9]{64}', item['Image']) is None:
            raise RuntimeError('Dependency image must have an immutable Docker ID')
        images[kind] = item['Image']
    if set(images) != {'runtime', 'documents', 'browser'}:
        raise RuntimeError('All three existing dependency image families are required')
    return images


def file_digest(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def verified_backup(root):
    manifest = json.loads((root / 'backup.json').read_text())
    path = root / 'database-before.dump'
    if (manifest.get('restore_list_verified') is not True or path.stat().st_size != manifest['bytes']
            or file_digest(path) != manifest['sha256']):
        raise RuntimeError('Full database backup was not verified')
    return manifest


def backup(root):
    path = root / 'database-before.dump'
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'wb') as stream:
        run(['docker', 'exec', 'dentro-db-1', 'pg_dump', '-U', 'dentro', '-d', 'dentro', '--format=custom'], stdout=stream)
    digest = file_digest(path)
    with path.open('rb') as stream, (root / 'backup-restore-list.private.log').open('wb') as log:
        run(['docker', 'exec', '-i', 'dentro-db-1', 'pg_restore', '--list'], stdin=stream, stdout=log)
    private(root / 'backup.json', {'sha256': digest, 'bytes': path.stat().st_size,
        'restore_list_verified': True, 'taken_at': int(time.time()), 'recovery_point': 'consistent snapshot before writer shutdown'})
    print(json.dumps({'backup_verified': True, 'bytes': path.stat().st_size}))


def image_user(details):
    user = details['Config']['User']
    if not isinstance(user, str) or user and re.fullmatch(r'[A-Za-z0-9_.-]+(?::[A-Za-z0-9_.-]+)?', user) is None:
        raise ValueError('Invalid dependency image user')
    return user if user else '0'


def verify_images(root, revision):
    expected = json.loads((root / 'source-manifest.json').read_text())
    script = """import hashlib,json,sys
from pathlib import Path
expected=json.load(sys.stdin);root=Path('/app/backend');actual={}
for path in root.rglob('*'):
    if path.is_file() and '__pycache__' not in path.parts and path.suffix!='.pyc':
        actual['backend/'+path.relative_to(root).as_posix()]=hashlib.sha256(path.read_bytes()).hexdigest()
print(json.dumps({'files':len(actual),'mismatches':[key for key,value in expected.items() if actual.get(key)!=value],'unexpected':sorted(set(actual)-set(expected))}))
"""
    bases = json.loads((root / 'dependency-images.private.json').read_text())
    verified = {}
    for kind in ('runtime', 'documents', 'browser'):
        image = 'dentro-' + kind + ':' + revision[:7]
        details = json.loads(output(['docker', 'image', 'inspect', image]))[0]
        base = json.loads(output(['docker', 'image', 'inspect', bases[kind]]))[0]
        if image_user(details) != image_user(base):
            raise RuntimeError('Candidate image user differs from dependency: ' + image)
        if (details['Config'].get('Labels', {}).get('org.opencontainers.image.revision') != revision
                or details['Config'].get('Labels', {}).get('org.dentro.runtime-family') != kind):
            raise RuntimeError('Candidate image revision label differs: ' + image)
        result = subprocess.run(['docker', 'run', '--rm', '-i', '--network', 'none', '--runtime', 'runc',
            '--cpus', '1', '--memory', '512m', '--read-only', '--entrypoint', 'python', details['Id'], '-c', script],
            input=json.dumps(expected), text=True, capture_output=True, check=True)
        receipt = json.loads(result.stdout)
        if receipt['mismatches'] or receipt['unexpected'] or receipt['files'] != len(expected):
            raise RuntimeError('Candidate source manifest differs: ' + image)
        verified[kind] = {'id': details['Id'], 'files': receipt['files']}
    private(root / 'verified-images.json', verified)
    overrides = json.loads((root / 'images.override.private.json').read_text())['services']
    families = json.loads((root / 'plan.json').read_text())['families']
    for name, service in overrides.items():
        service['family'] = families[name]
        service['image'] = verified[families[name]]['id']
    private(root / 'images.override.private.json', {'services': overrides})
    override_file(root / 'images.override.private.yaml', overrides)
    print(json.dumps({'images_verified': 3, 'backend_files': len(expected)}))



def health_checks(root):
    services = json.loads((root / 'plan.json').read_text())['services']
    paths = {'api': ('http://127.0.0.1:8000/api/health', 'postgresql'),
             'browser-worker': ('http://127.0.0.1:8003/health', 'cpu'),
             'semantic-search': ('http://127.0.0.1:8002/health', 'cpu')}
    for service, (url, expected) in paths.items():
        if service not in services:
            continue
        script = "from urllib.request import urlopen; print(urlopen(" + repr(url) + ",timeout=3).read().decode())"
        for attempt in range(20):
            result = subprocess.run(['docker', 'exec', 'dentro-' + service + '-1', 'python', '-c', script],
                                    text=True, capture_output=True)
            if result.returncode == 0:
                payload = json.loads(result.stdout)
                if payload.get('status') == 'ok' and payload.get('storage' if service == 'api' else 'device') == expected:
                    break
            if attempt == 19:
                raise RuntimeError('Staged service readiness failed: ' + service)
            time.sleep(1)


def require_rollback_window(root):
    if (root / 'writers-resumed.json').exists():
        raise RuntimeError('Writing workers resumed; automatic image-only rollback is no longer authorized')
    expected = json.loads((root / 'application-before.private.json').read_text())
    if database_state()['registry_sources'] != expected['registry_sources']:
        raise RuntimeError('Registry definitions changed; old-code protocol compatibility needs explicit recovery')
    before = json.loads((root / 'activation-before.json').read_text())
    current = activation_state()
    require_inactive(current)
    if current != before:
        raise RuntimeError('Ingestion activation state changed during the compatibility window')


def require_replica_count(planned, containers, service):
    expected = sum(item['Config']['Labels']['com.docker.compose.service'] == service for item in containers)
    configured = planned.get('deploy', {}).get('replicas', 1)
    if type(configured) is not int or configured != expected:
        raise RuntimeError('Compose replica count differs from captured running service: ' + service)


def prepare(root, release, revision, manifest_sha):
    if re.fullmatch('[a-f0-9]{40}', revision) is None:
        raise ValueError('Deployment requires a full tested Git revision')
    if root.is_symlink():
        raise ValueError('Maintenance directory cannot be a symlink')
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    root.chmod(0o700)
    if any((root / name).exists() for name in ('plan.json', 'containers-before.private.json', 'source-manifest.json', 'backup.json')):
        raise RuntimeError('Use a fresh maintenance state directory')
    manifest = tested_manifest(release, revision, manifest_sha)
    private(root / 'source-manifest.json', manifest)
    inactive = activation_state()
    require_inactive(inactive)
    private(root / 'activation-before.json', inactive)
    before = inventory()
    private(root / 'current-release-before.txt', str(Path('/home/iaia/dentro-current').resolve()))
    private(root / 'containers-before.private.json', before)
    scheduler = next(item for item in before if item['Name'] == '/dentro-scheduler-1')
    labels = scheduler['Config']['Labels']
    files = labels['com.docker.compose.project.config_files'].split(',')
    command = ['docker', 'compose', '--profile', '*', '-p', 'dentro', '--env-file', '/home/iaia/dentro/.env']
    for path in files:
        command.extend(['-f', path])
    overrides, rollback, targets, families = {}, {}, [], {}
    for item in before:
        label = item['Config'].get('Labels') or {}
        if not item['State']['Running'] or label.get('com.docker.compose.project') != 'dentro':
            continue
        service = label.get('com.docker.compose.service')
        if service in ('inference', 'model', 'source-agent'):
            continue
        kind = image_family(item)
        if kind is None:
            continue
        environment = dict(value.split('=', 1) for value in item['Config']['Env'])
        existing = {'image': item['Image'], 'environment': environment, 'command': item['Config']['Cmd'], 'family': kind}
        candidate = {**existing, 'image': 'dentro-' + kind + ':' + revision[:7]}
        families[service] = kind
        if service in overrides and overrides[service] != candidate:
            raise RuntimeError('Nonuniform service replicas require separate configuration: ' + service)
        overrides[service], rollback[service] = candidate, existing
        targets.append(item['Name'])
    private(root / 'dependency-images.private.json', dependency_images(before, overrides))
    private(root / 'images.override.private.json', {'services': overrides})
    private(root / 'rollback.override.private.json', {'services': rollback})
    override_file(root / 'images.override.private.yaml', overrides)
    override_file(root / 'rollback.override.private.yaml', rollback)
    private(root / 'base-command.private.json', command)
    private(root / 'plan.json', {'revision': revision, 'release': str(release), 'manifest_sha256': manifest_sha, 'families': families, 'services': sorted(overrides), 'targets': targets})
    api = next(item for item in before if item['Name'] == '/dentro-api-1')
    if any('\n' in value for value in api['Config']['Env']):
        raise RuntimeError('API environment cannot be represented as a private env file')
    private(root / 'api.env.private', '\n'.join(api['Config']['Env']) + '\n')
    with (root / 'schema-before.sql').open('wb') as stream:
        run(['docker', 'exec', 'dentro-db-1', 'pg_dump', '-U', 'dentro', '-d', 'dentro', '--schema-only'], stdout=stream)
    private(root / 'environment-before.private', Path('/home/iaia/dentro/.env').read_text())
    composed = json.loads(output([*command, '-f', str(root / 'images.override.private.yaml'), 'config', '--format', 'json']))
    private(root / 'compose-candidate.private.json', composed)
    for service in overrides:
        planned = composed['services'][service]
        require_replica_count(planned, [item for item in before if item['Name'] in targets], service)
        reference = next(item for item in before if item['Name'] in targets and item['Config']['Labels']['com.docker.compose.service'] == service)
        if {key: value for key, value in planned['environment'].items() if value is not None} != dict(value.split('=', 1) for value in reference['Config']['Env']):
            raise RuntimeError('Service environment drift: ' + service)
        if planned['command'] != reference['Config']['Cmd']:
            raise RuntimeError('Service command drift: ' + service)
        expected_memory = reference['HostConfig']['Memory']
        if int(planned.get('mem_limit', 0)) != expected_memory:
            raise RuntimeError('Service memory drift: ' + service)
        if int(float(planned.get('cpus', 0)) * 1000000000) != reference['HostConfig']['NanoCpus']:
            raise RuntimeError('Service CPU drift: ' + service)
    print(json.dumps({'prepared': True, 'services': len(overrides), 'containers': len(targets), 'revision': revision}))


def build(root, release, revision):
    plan = json.loads((root / 'plan.json').read_text())
    tested_manifest(release, revision, plan['manifest_sha256'])
    bases = json.loads((root / 'dependency-images.private.json').read_text())
    for kind, base in bases.items():
        alias = 'dentro-dependency-' + kind + ':' + base.split(':')[1]
        run(['docker', 'image', 'tag', base, alias])
        details = json.loads(output(['docker', 'image', 'inspect', alias]))[0]
        if details['Id'] != base:
            raise RuntimeError('Dependency image alias differs from its frozen ID')
        user = image_user(details)
        dockerfile = root / (kind + '.Dockerfile')
        cleanup = json.dumps(['python', '-c', "import shutil; shutil.rmtree('/app/backend')"])
        dockerfile.write_text('FROM ' + alias + '\nUSER 0\nRUN ' + cleanup + '\nCOPY backend/ /app/backend/\nUSER ' + user + '\nLABEL org.opencontainers.image.revision=' + revision + ' org.dentro.runtime-family=' + kind + '\n')
        image = 'dentro-' + kind + ':' + revision[:7]
        with (root / ('build-' + kind + '.log')).open('w') as log:
            run(['docker', 'build', '--pull=false', '-f', str(dockerfile), '-t', image, str(release)], stdout=log, stderr=subprocess.STDOUT)
        print(json.dumps({'built': image}), flush=True)


def compose(root, rollback=False):
    return json.loads((root / 'base-command.private.json').read_text()) + ['-f', str(root / ('rollback.override.private.yaml' if rollback else 'images.override.private.yaml'))]


def database_state():
    script = """import json,os,psycopg
result={}
with psycopg.connect(os.environ['DATABASE_URL']) as db:
    for table in ('users','documents','saved','user_region_preferences','user_collection_sources','registry_sources'):
        row=db.execute('SELECT count(*),md5(COALESCE(string_agg(row_to_json(t)::text, chr(10) ORDER BY row_to_json(t)::text),%s)) FROM '+table+' t', ('',)).fetchone()
        result[table]={'count':row[0],'digest':row[1]}
    result['catalog']=db.execute('SELECT revision,published_revision FROM catalog_state').fetchone()
print(json.dumps(result))
"""
    return json.loads(output(['docker', 'exec', 'dentro-api-1', 'python', '-c', script]))



def require_writers_stopped(root):
    plan = json.loads((root / 'plan.json').read_text())
    before = json.loads((root / 'containers-before.private.json').read_text())
    current = {item['Name']: item for item in inventory()}
    readers = {'api', 'browser-worker', 'semantic-search'}
    for item in before:
        if item['Name'] not in plan['targets'] or item['Config']['Labels']['com.docker.compose.service'] in readers:
            continue
        observed = current.get(item['Name'])
        if observed is None or observed['State']['Running']:
            raise RuntimeError('Captured writing service is not stopped: ' + item['Name'])


def require_stage_prerequisites(root):
    plan = json.loads((root / 'plan.json').read_text())
    for name in ('writers-stopped.json', 'schema-applied.json'):
        receipt = json.loads((root / name).read_text())
        if (receipt.get('revision') != plan['revision']
                or name == 'schema-applied.json' and receipt.get('schema_version') != 36):
            raise RuntimeError('Stage prerequisite is not a successful matching input: ' + name)
    if any((root / name).exists() for name in ('writers-resumed.json', 'rolled-back.json')):
        raise RuntimeError('Compatibility staging window is already closed')
    require_writers_stopped(root)
    require_rollback_window(root)


def stop(root):
    if any((root / name).exists() for name in ('writers-stopped.json', 'schema-applied.json', 'staged-rollout.json', 'writers-resumed.json', 'rolled-back.json')):
        raise RuntimeError('Writer shutdown cannot replace an existing maintenance checkpoint')
    precheck_launcher(root)
    verified_backup(root)
    if not (root / 'verified-images.json').is_file():
        raise RuntimeError('Verify candidate images before stopping writers')
    services = json.loads((root / 'plan.json').read_text())['services']
    run([*compose(root), 'stop', '-t', '120', 'scheduler'])
    workers = [service for service in services if service not in ('scheduler', 'api', 'browser-worker', 'semantic-search')]
    run([*compose(root), 'stop', '-t', '120', *workers])
    require_writers_stopped(root)
    private(root / 'application-before.private.json', database_state())
    private(root / 'writers-stopped.json', {'revision': json.loads((root / 'plan.json').read_text())['revision'], 'at': int(time.time())})
    print(json.dumps({'writing_workers_stopped': len(workers)}), flush=True)


def schema(root, revision):
    stopped = json.loads((root / 'writers-stopped.json').read_text())
    if stopped.get('revision') != revision or any((root / name).exists() for name in ('staged-rollout.json', 'writers-resumed.json', 'rolled-back.json')):
        raise RuntimeError('Schema application is outside the writer-stopped staging window')
    require_writers_stopped(root)
    require_inactive(activation_state())
    api = next(item for item in inventory() if item['Name'] == '/dentro-api-1')
    network = next(iter(api['NetworkSettings']['Networks']))
    image = json.loads((root / 'verified-images.json').read_text())['runtime']['id']
    with (root / 'schema-apply.log').open('w') as log:
        run(['docker', 'run', '--rm', '--runtime', 'runc', '--cpus', '2', '--memory', '2g', '--network', network, '--env-file', str(root / 'api.env.private'),
             '--volumes-from', 'dentro-api-1', '-e', 'PGOPTIONS=-c lock_timeout=10000 -c statement_timeout=120000',
             image, 'python', '-m', 'app.ingestion_migrate', 'schema'], stdout=log, stderr=subprocess.STDOUT)
    result = json.loads((root / 'schema-apply.log').read_text().splitlines()[-1])
    if result.get('schema_version') != 36 or result.get('activation') != 'unchanged':
        raise RuntimeError('Schema command did not confirm inactive schema36')
    if activation_state() != json.loads((root / 'activation-before.json').read_text()):
        raise RuntimeError('Schema application changed ingestion activation state')
    private(root / 'schema-applied.json', {'revision': revision, 'schema_version': 36, 'at': int(time.time())})
    print(json.dumps(result), flush=True)


def rollout(root, rollback=False):
    services = json.loads((root / 'plan.json').read_text())['services']
    if rollback:
        require_writers_stopped(root)
        require_rollback_window(root)
    else:
        require_stage_prerequisites(root)
        if (root / 'staged-rollout.json').exists():
            raise RuntimeError('Staged rollout already completed; verify or roll back')
    command = compose(root, rollback)
    groups = [['browser-worker'], ['api', 'semantic-search']] if not rollback else [['browser-worker'], ['api', 'semantic-search'], [service for service in services if service not in ('scheduler', 'api', 'browser-worker', 'semantic-search')], ['scheduler']]
    for group in groups:
        selected = [service for service in group if service in services]
        if selected:
            run([*command, 'up', '-d', '--no-deps', '--no-build', '--pull', 'never', *selected])
    if rollback:
        private(Path('/home/iaia/dentro/.env'), (root / 'environment-before.private').read_text())
        current = Path('/home/iaia/dentro-current')
        temporary = current.with_name('dentro-current.rollback.tmp')
        temporary.symlink_to((root / 'current-release-before.txt').read_text().strip())
        os.replace(temporary, current)
    if not rollback:
        private(root / 'staged-rollout.json', {'revision': json.loads((root / 'plan.json').read_text())['revision'], 'at': int(time.time())})
    if rollback:
        verify(root, json.loads((root / 'plan.json').read_text())['revision'], rollback=True)
        restore_launcher(root)
        private(root / 'rolled-back.json', {'at': int(time.time())})
    print(json.dumps({'rolled_out': 'legacy restored' if rollback else 'API/browser staged; writers remain stopped', 'rollback': rollback}), flush=True)


def launcher_body(services, command):
    if (not isinstance(services, list) or not services
            or any(not isinstance(name, str) or re.fullmatch('[a-z][a-z0-9-]*', name) is None
                   or name in ('inference', 'model', 'source-agent') for name in services) or len(set(services)) != len(services)
            or not isinstance(command, list) or command[:2] != ['docker', 'compose']
            or any(not isinstance(value, str) for value in command)):
        raise ValueError('Launcher requires captured CPU services and the exact Compose command')
    return ("#!/usr/bin/python3\nimport subprocess,sys\n"
            + 'command=' + repr(command) + '\nallowed=' + repr(sorted(services)) + '\n'
            + "args=sys.argv[1:]\n"
            + "if len(args)<2 or args[0]!='up' or any(name not in allowed for name in args[1:]):\n"
            + "    sys.exit('Use: dentro-compose up <explicit captured CPU services>; global up and GPU services are refused')\n"
            + "subprocess.run(command+['up','-d','--no-deps','--no-build','--pull','never']+args[1:],check=True)\n").encode()


def precheck_launcher(root, path=Path('/home/iaia/dentro-compose')):
    if (path.is_symlink() or path.exists() and not path.is_file()
            or not os.access(path.parent, os.W_OK)
            or path.with_name(path.name + '.deploy.tmp').exists()
            or (root / 'launcher-installed.json').exists()):
        raise RuntimeError('Launcher path or installation checkpoint is not ready')
    if path.exists():
        path.read_bytes()


def verify_launcher(root):
    receipt = json.loads((root / 'launcher-installed.json').read_text())
    path = Path(receipt['path'])
    if path.is_symlink() or not path.is_file() or file_digest(path) != receipt['sha256']:
        raise RuntimeError('Durable launcher differs from the installed release')


def install_launcher(root, path=Path('/home/iaia/dentro-compose')):
    precheck_launcher(root, path)
    plan = json.loads((root / 'plan.json').read_text())
    body = launcher_body(plan['services'], compose(root))
    prior = None
    if path.exists():
        previous = path.read_bytes()
        backup_path = root / 'launcher-before.private'
        with backup_path.open('xb') as stream:
            stream.write(previous)
        backup_path.chmod(0o600)
        prior = {'sha256': hashlib.sha256(previous).hexdigest(), 'mode': path.stat().st_mode & 0o777}
    temporary = path.with_name(path.name + '.deploy.tmp')
    with temporary.open('xb') as stream:
        stream.write(body)
    temporary.chmod(0o700)
    os.replace(temporary, path)
    private(root / 'launcher-installed.json', {'path': str(path), 'sha256': hashlib.sha256(body).hexdigest(), 'prior': prior})


def restore_launcher(root):
    receipt_path = root / 'launcher-installed.json'
    if not receipt_path.exists():
        return
    receipt = json.loads(receipt_path.read_text())
    path = Path(receipt['path'])
    if path.is_symlink() or file_digest(path) != receipt['sha256']:
        raise RuntimeError('Launcher changed after installation; refusing replacement')
    prior = receipt['prior']
    if prior is None:
        disabled = root / 'launcher-retained.disabled'
        if disabled.exists():
            raise RuntimeError('Retained disabled launcher already exists')
        os.replace(path, disabled)
        return
    backup_path = root / 'launcher-before.private'
    if file_digest(backup_path) != prior['sha256']:
        raise RuntimeError('Previous launcher backup differs')
    temporary = path.with_name(path.name + '.rollback.tmp')
    with temporary.open('xb') as stream:
        stream.write(backup_path.read_bytes())
    temporary.chmod(prior['mode'])
    os.replace(temporary, path)


def resume(root):
    require_stage_prerequisites(root)
    staged = json.loads((root / 'staged-rollout.json').read_text())
    plan = json.loads((root / 'plan.json').read_text())
    if staged.get('revision') != plan['revision']:
        raise RuntimeError('Staged rollout belongs to another release')
    receipt = json.loads((root / 'verification.json').read_text())
    if receipt.get('phase') != 'staged':
        raise RuntimeError('Staged services must be verified before resuming writers')
    verify(root, plan['revision'])
    private(root / 'writers-resumed.json', {'at': int(time.time()), 'automatic_image_rollback': False})
    services = json.loads((root / 'plan.json').read_text())['services']
    workers = [name for name in services if name not in ('api', 'semantic-search', 'browser-worker', 'scheduler')]
    for group in (workers, ['scheduler']):
        if group:
            run([*compose(root), 'up', '-d', '--no-deps', '--no-build', '--pull', 'never', *group])
    current = Path('/home/iaia/dentro-current')
    temporary = current.with_name('dentro-current.deploy.tmp')
    temporary.symlink_to(json.loads((root / 'plan.json').read_text())['release'])
    os.replace(temporary, current)
    install_launcher(root)


def verify(root, revision, rollback=False):
    plan = json.loads((root / 'plan.json').read_text())
    if not rollback and not (root / 'writers-resumed.json').exists():
        require_stage_prerequisites(root)
        staged = json.loads((root / 'staged-rollout.json').read_text())
        if staged.get('revision') != revision:
            raise RuntimeError('Staged rollout does not match the verified revision')
    before = json.loads((root / 'containers-before.private.json').read_text())
    after = {item['Name']: item for item in inventory()}
    resumed = rollback or (root / 'writers-resumed.json').exists()
    if resumed and not rollback:
        verify_launcher(root)
    expected_images = json.loads((root / 'verified-images.json').read_text())
    for item in before:
        current = after.get(item['Name'])
        if item['Name'] in plan['targets']:
            service = item['Config']['Labels']['com.docker.compose.service']
            if not resumed and service not in ('api', 'semantic-search', 'browser-worker'):
                if current is None or current['State']['Running']:
                    raise RuntimeError('A writing service resumed before staged verification: ' + item['Name'])
                continue
            if current is None or not current['State']['Running']:
                raise RuntimeError('Updated service is not running: ' + item['Name'])
            kind = image_family(item)
            if kind is None or image_family(current) != kind:
                raise RuntimeError('Updated service runtime family differs: ' + item['Name'])
            expected_image = item['Image'] if rollback else expected_images[kind]['id']
            if current['Image'] != expected_image:
                raise RuntimeError('Updated service has a different image: ' + item['Name'])
            if (dict(value.split('=', 1) for value in current['Config']['Env']) != dict(value.split('=', 1) for value in item['Config']['Env'])
                    or current['Config']['Cmd'] != item['Config']['Cmd']
                    or any(current['HostConfig'].get(key) != item['HostConfig'].get(key) for key in ('Memory', 'NanoCpus', 'Runtime', 'Devices', 'DeviceRequests'))
                    or _mounts(current) != _mounts(item)):
                raise RuntimeError('Updated service configuration drift: ' + item['Name'])
        else:
            require_protected_unchanged(item, current)
    unexpected = set(after) - {item['Name'] for item in before}
    if unexpected:
        raise RuntimeError('Unexpected containers appeared during compatibility deployment: ' + ','.join(sorted(unexpected)))
    activation = activation_state()
    require_inactive(activation)
    if activation != json.loads((root / 'activation-before.json').read_text()):
        raise RuntimeError('Compatibility deployment changed ingestion activation state')
    health_checks(root)
    private(root / 'containers-after.private.json', list(after.values()))
    baseline = json.loads((root / 'application-before.private.json').read_text())
    current = database_state()
    for table in ('users', 'documents', 'saved', 'user_region_preferences', 'user_collection_sources'):
        if current[table] != baseline[table]:
            raise RuntimeError('Account or private-data signature changed: ' + table)
    if not resumed or rollback:
        if current['registry_sources'] != baseline['registry_sources']:
            raise RuntimeError('Registry compatibility changed before writing workers resumed')
    if any(current['catalog'][index] < baseline['catalog'][index] for index in (0, 1)):
        raise RuntimeError('Catalog revision moved backwards')
    private(root / 'application-after.private.json', current)
    receipt = {'phase': 'rolled_back' if rollback else 'resumed' if resumed else 'staged', 'revision': revision, 'services': len(plan['services']), 'updated_containers': len(plan['targets']),
               'protected_containers': len(before) - len(plan['targets']), 'protected_state_and_pid_preserved': True,
               'source_routes_activated': False, 'account_private_signatures_preserved': True,
               'verified_at': int(time.time())}
    private(root / 'verification.json', receipt)
    print(json.dumps(receipt), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('phase', choices=('prepare', 'build', 'verify-images', 'backup', 'stop', 'schema', 'rollout', 'rollback', 'verify', 'resume'))
    parser.add_argument('root', type=Path)
    parser.add_argument('release', type=Path)
    parser.add_argument('revision')
    parser.add_argument('--manifest-sha256')
    args = parser.parse_args()
    if args.phase != 'prepare':
        plan = json.loads((args.root / 'plan.json').read_text())
        if plan['revision'] != args.revision or Path(plan['release']).resolve() != args.release.resolve():
            raise RuntimeError('Deployment phase does not match its frozen release plan')
    if args.phase == 'verify-images':
        verify_images(args.root, args.revision)
    elif args.phase == 'backup':
        backup(args.root)
    elif args.phase == 'resume':
        resume(args.root)
    elif args.phase == 'prepare':
        prepare(args.root, args.release, args.revision, args.manifest_sha256)
    elif args.phase == 'build':
        build(args.root, args.release, args.revision)
    elif args.phase == 'schema':
        schema(args.root, args.revision)
    elif args.phase == 'verify':
        verify(args.root, args.revision)
    elif args.phase in ('rollout', 'rollback'):
        rollout(args.root, args.phase == 'rollback')
    else:
        stop(args.root)
