"""Apply candidate schema only with complete bound proofs and a bounded transaction."""
import hashlib
import json
import os
from pathlib import Path
import signal
import time
import psycopg
from psycopg import sql

ROOT=Path('/task')
EXPECTED='7703332848834527266'
DEADLINE=float(os.environ['ST16_SCHEMA_DEADLINE'])
DSN=os.environ['ST16_DATABASE_URL']


def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()


def proof_errors(aggregate,baseline,ranges,inventory,checksums,private,noop,manifest,remaining):
    errors=[]
    if remaining<240: errors.append('less than 240 seconds remain for bounded DDL and commit-state verification')
    if not (inventory.get('complete') and inventory.get('manifest_sha256')==manifest and checksums.get('exit')==0 and checksums.get('manifest_sha256')==manifest and checksums.get('system_identifier')==EXPECTED): errors.append('clone or checksum proof incomplete')
    if aggregate.get('identity')!=EXPECTED or aggregate.get('manifest_sha256')!=manifest or not aggregate.get('integrity',{}).get('complete'): errors.append('integrity proof incomplete')
    if baseline.get('system_identifier')!=EXPECTED or baseline.get('manifest_sha256')!=manifest: errors.append('baseline identity mismatch')
    missing={name for name,entry in baseline.get('tables',{}).items() if 'fingerprint' not in entry}
    if missing!={'source_observations'} or len(baseline.get('tables',{}))!=172: errors.append('original table fingerprints incomplete')
    origins=baseline.get('observation_origins') or {}
    if origins.get('rows')!=ranges.get('bounds',{}).get('count') or origins.get('missing_runs')!=0: errors.append('full origin proof incomplete')
    if not ranges.get('complete') or ranges.get('system_identifier')!=EXPECTED or ranges.get('manifest_sha256')!=manifest or ranges.get('origin',{}).get('missing_runs')!=0: errors.append('observation value range proof incomplete')
    if not private.get('complete') or private.get('system_identifier')!=EXPECTED or private.get('manifest_sha256')!=manifest: errors.append('private state proof incomplete')
    expected_singletons={'workspace_scan','catalog_state','extraction_scan','ingestion_hierarchy_publication_state','ingestion_inspection_policy','ingestion_history_dispatch','ingestion_processing_policy','ingestion_dispatch_state'}
    if (not noop.get('complete') or noop.get('system_identifier')!=EXPECTED or noop.get('manifest_sha256')!=manifest or
        set(noop.get('missing_singletons',{}))!=expected_singletons or any(noop.get('missing_singletons',{}).values()) or noop.get('missing_enrollments')!=0): errors.append('schema replay no-op proof incomplete')
    return errors


def timeout(signum,frame): raise TimeoutError('Bounded schema operation timed out; verify commit state')


def main():
    if psycopg.conninfo.conninfo_to_dict(DSN).get('host')!='/socket': raise ValueError('Expected private socket')
    paths={'aggregate':'resume-aggregate-final-preddl.json','baseline':'full-baseline-20261115T2232/checkpoint.json',
           'ranges':'observation-ranges-20261115T2240/checkpoint.json','inventory':'clone-inventory.json',
           'checksums':'checksums-result.json','private':'private-before.json','noop':'resume-replay-noop-proof.json'}
    docs={key:json.loads((ROOT/name).read_text()) for key,name in paths.items()}
    manifest=sha(ROOT/'clone-manifest.jsonl')
    errors=proof_errors(*(docs[key] for key in ('aggregate','baseline','ranges','inventory','checksums','private','noop')),manifest,DEADLINE-time.time())
    if docs['aggregate'].get('inputs',{}).get('baseline')!=sha(ROOT/paths['baseline']) or docs['aggregate'].get('inputs',{}).get('ranges')!=sha(ROOT/paths['ranges']): errors.append('aggregate checkpoint binding mismatch')
    catalog_path=ROOT/'resume-catalog-before.json'
    if not catalog_path.exists() or sha(catalog_path)!='cf24147a8d626f67235bbae17a59990a9df6aab9ff8468a527a98d5a1f9168b5': errors.append('extended catalog receipt identity mismatch')
    for name,expected in (('resume3-catalog-before.json','d685e10f145a6f815d1bc0ee4b03cee017ab255641ea3fb71d13a541cf7773ea'),
                          ('resume3-acl-before.json','7250d43a73d3e5e74a0126fe26f5bad63024dc4eb43f972833e038b819a0ddc4')):
        path=ROOT/name
        if not path.exists() or sha(path)!=expected: errors.append(name+' identity mismatch')
    for name,expected in (('st16_catalog_before.sql','26dd639d5a8b935fb97118d6fe62918afd2015085cc88ced76d869e1af3b5062'),
                          ('st16_resume3_catalog.sql','117652e5dd6de3cf890322d75d978e7b15455ffc8e0839087565ef2033807dcd'),
                          ('st16_resume3_acl.sql','8b35d992f9ecb5ed38aca96ae60f54b2a8791381852b57818acc2f690ddcac62')):
        if not (ROOT/name).exists() or sha(ROOT/name)!=expected: errors.append(name+' query identity mismatch')
    for label,path in (('plan','amcheck-resume-plan.json'),('original_checkpoint','amcheck.json')):
        if docs['aggregate'].get('inputs',{}).get(label)!=sha(ROOT/path): errors.append(label+' binding mismatch')
    if errors: raise ValueError('; '.join(errors))
    options='-c lock_timeout=5000 -c statement_timeout=120000'
    bounded=psycopg.conninfo.make_conninfo(DSN,options=options,connect_timeout='5')
    preflight=psycopg.conninfo.make_conninfo(DSN,options='-c default_transaction_read_only=on -c statement_timeout=5000 -c lock_timeout=3000',connect_timeout='5')
    with psycopg.connect(preflight,autocommit=True) as db:
        identity=db.execute("SELECT system_identifier::text,current_database(),inet_server_addr(),current_setting('data_directory') FROM pg_control_system()").fetchone()
        versions=db.execute('SELECT version FROM ingestion_schema_versions ORDER BY version').fetchall()
        active=db.execute("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() AND state<>'idle'").fetchone()[0]
        current_catalog=db.execute((ROOT/'st16_catalog_before.sql').read_text()).fetchone()[0]
        if current_catalog!=json.loads((ROOT/'resume-catalog-before.json').read_text()): raise ValueError('Pre-existing catalog changed')
        for query,receipt in (('st16_resume3_catalog.sql','resume3-catalog-before.json'),
                              ('st16_resume3_acl.sql','resume3-acl-before.json')):
            if db.execute((ROOT/query).read_text()).fetchone()[0]!=json.loads((ROOT/receipt).read_text()):
                raise ValueError('Pre-existing catalog or permissions changed')
        for name in docs['noop']['missing_singletons']:
            missing=db.execute(sql.SQL('SELECT NOT EXISTS(SELECT 1 FROM {} WHERE id=1)').format(sql.Identifier('public',name))).fetchone()[0]
            if missing: raise ValueError('Schema replay singleton is missing')
        missing=db.execute('SELECT count(*) FROM ((SELECT document_sha256 FROM public.page_validation_requirements UNION SELECT document_sha256 FROM public.page_validation_candidates) EXCEPT SELECT document_sha256 FROM public.page_validation_enrollments) AS missing').fetchone()[0]
        if missing: raise ValueError('Schema replay would insert enrollment rows')
    if identity!=(EXPECTED,'dentro',None,'/var/lib/postgresql/data') or [list(v) for v in versions]!=docs['ranges']['schema_versions'] or active:
        raise ValueError('Live candidate identity, versions or active work do not match proof')
    from app.postgres import PostgresRepository,schema_contract
    contract=schema_contract()
    if max(contract['versions'])!=67 or contract['fingerprint']!='c37cc9aca58ef311940a87dd61dacb53a11df789b6d4c03d4d1f2e9092e9aac5': raise ValueError('Unqualified schema contract')
    if DEADLINE-time.time()<240: raise TimeoutError('Insufficient time remains for bounded DDL')
    signal.signal(signal.SIGALRM,timeout); signal.alarm(min(150,max(1,int(DEADLINE-time.time()-60))))
    failure=None; committed=False; after=None
    try:
        try:
            PostgresRepository(bounded)
        except Exception as exc:
            failure=type(exc).__name__
        short=psycopg.conninfo.make_conninfo(DSN,options='-c statement_timeout=5000 -c lock_timeout=3000',connect_timeout='5')
        with psycopg.connect(short,autocommit=True) as db:
            after=db.execute('SELECT max(version) FROM ingestion_schema_versions').fetchone()[0]
            fingerprint=db.execute('SELECT fingerprint FROM application_schema_state WHERE id=1').fetchone()[0]
        committed=after==67 and fingerprint==contract['fingerprint']
    except Exception as exc:
        failure=(failure+'; ' if failure else '')+type(exc).__name__
    finally:
        signal.alarm(0)
    result={'committed':committed,'error_type':failure,'schema_max':after,'system_identifier':EXPECTED,'manifest_sha256':manifest,
            'postflight_complete':False,'utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())}
    with (ROOT/'resume-schema-result.json').open('x') as output: json.dump(result,output,indent=2,sort_keys=True); output.write('\n')
    print(json.dumps(result),flush=True)
    if not committed: raise SystemExit(1)


if __name__=='__main__': main()
