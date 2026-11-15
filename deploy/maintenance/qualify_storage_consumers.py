"""Exercise a closed ST14 consumer cohort on a cold copy of a stopped candidate."""
import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import time

DATABASE = 'dentro_candidate_st14'
PGDATA = '/var/lib/postgresql/data'
# A new executable or role needs an explicit qualification entry before it can receive a secret.
RECIPIENTS = {
    'api': ('runtime', ['uvicorn','app.main:app','--host','127.0.0.1','--port','8000']),
    'publication-worker': ('runtime', ['python','-m','app.worker','--kind','publication','--once']),
    'page-validation-worker': ('validator', ['python','-m','app.worker','--kind','page-validation','--once']),
    'normalize-start': ('migration', ['python','tools/normalize_observations.py','--candidate','st14-clone',
                                      '--source','st14-handoff','start']),
    'owner-inspection': ('maintenance', ['psql','-XAt','-v','ON_ERROR_STOP=1','-c',
        'SELECT session_user,current_user,mode FROM observation_storage_control']),
}
BOOT = 'umask 077; IFS= read -r line || exit 1; printf "%s\\n" "$line" > "$PGPASSFILE"; unset line; exec "$@"'


def docker(*args, stdin=None, timeout=60):
    result = subprocess.run(['docker',*args], input=stdin, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        # SQL and stdin can contain a verifier. Never echo the provisioning statement on failure.
        raise RuntimeError('Docker operation failed: ' + args[0] + (' (private input)' if stdin else ' '+result.stderr[-500:]))
    return result.stdout.strip()


def inspect(name):
    return json.loads(docker('inspect',name))[0]


def verifier(password):
    salt = os.urandom(16)
    key = hashlib.pbkdf2_hmac('sha256',password.encode(),salt,4096)
    stored = hashlib.sha256(hmac.digest(key,b'Client Key','sha256')).digest()
    server = hmac.digest(key,b'Server Key','sha256')
    salt,stored,server = (base64.b64encode(v).decode() for v in (salt,stored,server))
    return f'SCRAM-SHA-256$4096:{salt}${stored}:{server}'


def admin(db, statement):
    return docker('exec','-i','-u','postgres',db,'psql','-XAtq','-v','ON_ERROR_STOP=1',
                  '-d',DATABASE,stdin=statement+'\n')


def copy_database(source, prefix):
    original = inspect(source)
    if (original['State']['Status'],original['State']['ExitCode'],original['HostConfig']['NetworkMode']) != ('exited',0,'none'):
        raise ValueError('A cleanly stopped, network-isolated candidate is required')
    volume, = [m['Name'] for m in original['Mounts'] if m['Type']=='volume' and m['Destination']==PGDATA]
    pg = original['Image']
    clone = prefix+'-data'
    docker('volume','create',clone)
    docker('run','--rm','--network','none','--mount',f'type=volume,src={volume},dst=/original,readonly',
           '--mount',f'type=volume,src={clone},dst=/copy','--entrypoint','sh',pg,'-ec',
           'test ! -e /original/postmaster.pid && test ! -e /copy/PG_VERSION && cp -a /original/. /copy/')
    db = prefix+'-db'
    docker('run','-d','--name',db,'--network','none','--cpus','.6','--memory','768m',
           '--mount',f'type=volume,src={clone},dst={PGDATA}',pg,'postgres','-c','listen_addresses=127.0.0.1',
           '-c','log_connections=on','-c','shared_buffers=48MB')
    return db,pg,clone


def run_recipient(db, prefix, name, image, password):
    kind, command = RECIPIENTS[name]
    user = 'dentro_candidate_'+kind+'_v1'
    container = prefix+'-'+name
    env = dict(PGDATABASE=DATABASE,PGUSER=user,PGHOST='127.0.0.1',PGAPPNAME=name,
               PGPASSFILE='/tmp/pgpass',DATABASE_URL=f'postgresql://{user}@127.0.0.1/{DATABASE}',
               DENTRO_DATA_DIR='/tmp/data',DENTRO_AGENT_ENABLED='0',PYTHONDONTWRITEBYTECODE='1')
    if kind=='maintenance':
        env['PGOPTIONS']='-c role=dentro_candidate_owner_v1 -c default_transaction_read_only=on'
    options = [bit for key,value in env.items() for bit in ('-e',key+'='+value)]
    docker('create','-i','--name',container,'--network','container:'+db,'--read-only','--cap-drop','ALL',
           '--security-opt','no-new-privileges','--cpus','1','--memory','768m','--tmpfs','/tmp:mode=1777',
           *options,'--entrypoint','sh',image,'-ec',BOOT,'candidate',*command)
    with subprocess.Popen(['docker','start','-ai',container],stdin=subprocess.PIPE,
                          stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,text=True) as process:
        try:
            process.stdin.write(f'127.0.0.1:5432:{DATABASE}:{user}:{password}\n')
            process.stdin.close()
            if name=='api':
                probe = ('import urllib.request as u,time\nfor _ in range(80):\n'
                         ' try:\n  assert u.urlopen("http://127.0.0.1:8000/api/catalog",timeout=2).status==200;break\n'
                         ' except OSError: time.sleep(.2)\nelse: raise RuntimeError("API did not serve catalog")')
                for _ in range(50):
                    if inspect(container)['State']['Running']:
                        break
                    time.sleep(.1)
                docker('exec',container,'python','-c',probe,timeout=30)
                docker('stop','--time','15',container)
            process.wait(timeout=30)
        finally:
            if process.poll() is None:
                docker('stop','--time','5',container)
    state = inspect(container)
    if state['State']['ExitCode'] or state['Image']!=image or state['Config']['Cmd']!=['-ec',BOOT,'candidate',*command]:
        raise RuntimeError('Consumer failed qualification: '+container)
    return container


def inventory(db, volume, recipients, passwords):
    ids = docker('ps','-aq').splitlines()
    containers = json.loads(docker('inspect',*ids))
    data_path = docker('volume','inspect',volume,'--format','{{.Mountpoint}}')
    namespace = {db,inspect(db)['Id']}
    services = set()
    for container in containers:
        name = container['Name'].lstrip('/')
        cfg = container['Config']
        labels = cfg.get('Labels') or {}
        if labels.get('com.docker.compose.service'):
            services.add(labels['com.docker.compose.service'])
        if any(secret in json.dumps(container) for secret in passwords.values()):
            raise RuntimeError('Persisted plaintext credential in container configuration: '+name)
        peer = container['HostConfig']['NetworkMode'].removeprefix('container:') in namespace
        if peer != (name in recipients):
            raise RuntimeError('Unexpected candidate network access: '+name)
        for mount in container['Mounts']:
            path = mount.get('Source')
            if path and os.path.commonpath((path,data_path))==path and name!=db:
                raise RuntimeError('Another container can read the candidate data volume: '+name)
    return {'inspected_containers':len(ids),'observed_compose_services':sorted(services)}


def qualify(source, app_image):
    if not re.fullmatch('sha256:[a-f0-9]{64}',app_image):
        raise ValueError('Pin the qualified application image by content ID')
    prefix = 'dentro-st14-cohort-'+secrets.token_hex(5)
    db,pg,volume = copy_database(source,prefix)
    passwords = {kind:secrets.token_urlsafe(48) for kind,_ in RECIPIENTS.values()}
    recipients = {}
    try:
        for _ in range(50):
            if subprocess.run(['docker','exec','-u','postgres',db,'pg_isready','-q']).returncode==0:
                break
            time.sleep(.3)
        if admin(db,'SELECT mode FROM observation_storage_control')!='inline_only' or admin(db,'SELECT count(*) FROM worker_jobs')!='0':
            raise ValueError('Only an idle inline-only candidate fixture is eligible')
        inventory(db,volume,{},passwords)
        logins = set(admin(db,'SELECT rolname FROM pg_roles WHERE rolcanlogin').splitlines())
        expected_users = {'dentro_candidate_'+kind+'_v1' for kind in passwords}
        if logins != expected_users | {'postgres'} or admin(db,
                "SELECT rolpassword IS NULL FROM pg_authid WHERE rolname='postgres'")!='t':
            raise ValueError('Unexpected login or remotely usable bootstrap password')
        for kind,password in passwords.items():
            admin(db,f"ALTER ROLE dentro_candidate_{kind}_v1 PASSWORD '{verifier(password)}'")
        for name,(kind,_) in RECIPIENTS.items():
            recipients[run_recipient(db,prefix,name,pg if kind=='maintenance' else app_image,passwords[kind])] = kind
        receipt = inventory(db,volume,recipients,passwords)
        result = subprocess.run(['docker','logs',db],capture_output=True,text=True,check=True)
        logs = result.stdout+result.stderr
        authorized = set()
        for line in logs.splitlines():
            entry = re.search(r'connection authorized: user=(dentro_candidate_\w+) database=(\S+)(.*)',line)
            if entry:
                app = re.search(r' application_name=(\S+)',entry[3])
                authorized.add((entry[1],entry[2],app[1] if app else ''))
        expected = {('dentro_candidate_'+kind+'_v1',DATABASE,name) for name,(kind,_) in RECIPIENTS.items()}
        if authorized != expected:
            raise ValueError('Observed database clients differ from the closed recipient list')
        receipt = {**receipt,'database':db,'application_image':app_image,'postgres_image':pg,
                   'verified_recipients':recipients,'database_clients':sorted(authorized)}
    finally:
        try:
            for kind in passwords:
                admin(db,f'ALTER ROLE dentro_candidate_{kind}_v1 PASSWORD NULL')
            if admin(db,"SELECT count(*) FROM pg_authid WHERE rolname LIKE 'dentro_candidate_%' AND rolpassword IS NOT NULL")!='0':
                raise RuntimeError('A candidate password remains active')
        finally:
            docker('stop','--time','45',db)
    if inspect(db)['State']['ExitCode'] != 0:
        raise RuntimeError('Candidate did not stop cleanly')
    print(json.dumps({**receipt,'passwords_cleared':True,'database_stopped':True},sort_keys=True))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stopped-candidate',required=True)
    parser.add_argument('--application-image',required=True)
    args = parser.parse_args()
    qualify(args.stopped_candidate,args.application_image)
