"""Initialize only the qualified isolated ST17 conversion candidate."""
import hashlib,json,os,sys,time
from pathlib import Path
import psycopg
sys.path.insert(0,'/proof')
sys.path.insert(0,'/proof/backend')
from app.observation_content import storage_policy
from app.observation_storage_migration import create_plan
from app.observation_storage_conversion import start_conversion
from tools.normalize_observations import MigrationRepository
ROOT=Path('/work'); SOURCE='st16-postflight-b1dd292eb4fe4837e95f924aad56b4362ba7ca7e7b3aa78e57a7e1ce17886c33'
CANDIDATE='st17-isolated-complete-copy'; EXPECTED='7703332848834527266'
ADMIN=os.environ['ST17_DATABASE_URL']; ROLE_SHA='e1dc8d45d4d6433e18f6614385ce0afff504d3d9b8ebc8f384735cfaf3f541d9'

def record(stage, **values):
    with (ROOT/'initialize.jsonl').open('a') as output:
        output.write(json.dumps({'stage':stage,**values},sort_keys=True,default=str)+'\n'); output.flush(); os.fsync(output.fileno())

def main():
    if psycopg.conninfo.conninfo_to_dict(ADMIN).get('host')!='/socket': raise ValueError('Private candidate socket required')
    proof=Path('/st16/resume3-postflight-final.json')
    if hashlib.sha256(proof.read_bytes()).hexdigest()!='b1dd292eb4fe4837e95f924aad56b4362ba7ca7e7b3aa78e57a7e1ce17886c33' or not json.loads(proof.read_text())['complete']:
        raise ValueError('Qualified ST16 proof required')
    roles=ROOT/'storage-write-roles.sql'
    if hashlib.sha256(roles.read_bytes()).hexdigest()!=ROLE_SHA: raise ValueError('Unqualified role setup')
    bounded=psycopg.conninfo.make_conninfo(ADMIN,options='-c lock_timeout=3000 -c statement_timeout=30000',connect_timeout='5')
    policy,descriptor=storage_policy(); description=json.dumps(descriptor,sort_keys=True,ensure_ascii=True,separators=(',',':'))
    with psycopg.connect(bounded) as db:
        ident=db.execute("SELECT system_identifier::text,current_database(),inet_server_addr(),current_setting('data_directory') FROM pg_control_system()").fetchone()
        if ident!=(EXPECTED,'dentro',None,'/var/lib/postgresql/data'): raise ValueError('Unexpected candidate')
        if db.execute('SELECT max(version) FROM ingestion_schema_versions').fetchone()[0]!=67: raise ValueError('Unexpected schema')
        if db.execute('SELECT mode,revision,write_policy_id FROM observation_storage_control WHERE id=1').fetchone()!=('inline_only',0,None): raise ValueError('Candidate control is not pristine')
        if db.execute("SELECT count(*) FROM pg_roles WHERE rolname IN ('dentro_storage_runtime','dentro_storage_migrator','dentro_storage_executor','dentro_st17_migrator','dentro_st17_runtime')").fetchone()[0]: raise ValueError('Unexpected pre-existing ST17 roles')
        if db.execute('SELECT count(*) FROM observation_storage_migrations').fetchone()[0]: raise ValueError('Candidate already has migration work')
        db.execute(roles.read_text())
        db.execute('CREATE ROLE dentro_st17_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS')
        db.execute('CREATE ROLE dentro_st17_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS')
        db.execute('GRANT dentro_storage_migrator TO dentro_st17_migrator')
        db.execute('GRANT dentro_storage_runtime TO dentro_st17_runtime')
        db.execute('INSERT INTO observation_storage_policies(policy_id,descriptor) VALUES(%s,%s)',(policy,description))
        db.execute("UPDATE observation_storage_control SET mode='mixed',revision=1,write_policy_id=%s,receipt=%s,actor='st17-isolated',updated_at=clock_timestamp() WHERE id=1",(policy,'{"scope":"st17-isolated-candidate"}'))
    record('restricted_roles_and_control',policy_id=policy,mode='mixed',revision=1)
    migrator=psycopg.conninfo.make_conninfo(ADMIN,user='dentro_st17_migrator')
    repo=MigrationRepository(migrator)
    plan=create_plan(repo,CANDIDATE,SOURCE,row_limit=5,byte_limit=32*1024*1024)
    record('plan',**plan)
    result=start_conversion(repo,plan['migration_id'],CANDIDATE,SOURCE,policy,max_attempts=3)
    record('conversion_started',migration_id=plan['migration_id'],cursor=result['cursor'],revision=result['revision'],max_attempts=result['max_attempts'])
    with (ROOT/'plan.json').open('x') as out:
        json.dump(plan,out,sort_keys=True,indent=2); out.write('\n'); out.flush(); os.fsync(out.fileno())
    print(json.dumps({'migration_id':plan['migration_id'],'cursor':0,'ceiling':plan['ceiling'],'policy_id':policy,'row_limit':plan['row_limit'],'byte_limit':plan['byte_limit']}),flush=True)

if __name__=='__main__': main()
