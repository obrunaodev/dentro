"""Prove repository schema replay's pre-existing-table inserts are no-ops."""
import hashlib,json,os
from pathlib import Path
import psycopg
from psycopg import sql
ROOT=Path('/task'); EXPECTED='7703332848834527266'
TABLES=['workspace_scan','catalog_state','extraction_scan','ingestion_hierarchy_publication_state',
        'ingestion_inspection_policy','ingestion_history_dispatch','ingestion_processing_policy','ingestion_dispatch_state']
url=psycopg.conninfo.make_conninfo(os.environ['ST16_DATABASE_URL'],options='-c default_transaction_read_only=on -c statement_timeout=30000')
if psycopg.conninfo.conninfo_to_dict(url).get('host')!='/socket': raise ValueError('Expected private socket')
with psycopg.connect(url,autocommit=True) as db:
    identity=db.execute("SELECT system_identifier::text,current_database(),inet_server_addr(),current_setting('data_directory') FROM pg_control_system()").fetchone()
    if identity!=(EXPECTED,'dentro',None,'/var/lib/postgresql/data'): raise ValueError('Unexpected target')
    missing={name:db.execute(sql.SQL('SELECT NOT EXISTS(SELECT 1 FROM {} WHERE id=1)').format(sql.Identifier('public',name))).fetchone()[0] for name in TABLES}
    missing_enrollments=db.execute('''SELECT count(*) FROM ((SELECT document_sha256 FROM public.page_validation_requirements UNION SELECT document_sha256 FROM public.page_validation_candidates) EXCEPT SELECT document_sha256 FROM public.page_validation_enrollments) AS missing''').fetchone()[0]
result={'complete':not any(missing.values()) and missing_enrollments==0,'system_identifier':EXPECTED,
    'manifest_sha256':hashlib.sha256((ROOT/'clone-manifest.jsonl').read_bytes()).hexdigest(),
    'missing_singletons':missing,'missing_enrollments':missing_enrollments,'script_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
with (ROOT/'resume-replay-noop-proof.json').open('x') as f: json.dump(result,f,indent=2,sort_keys=True); f.write('\n')
print(json.dumps(result),flush=True)
