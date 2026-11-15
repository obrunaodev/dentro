"""Run the existing additive schema path only after complete isolated-copy proofs."""
import hashlib
import json
import os
from pathlib import Path
import signal
import sys
import time

import psycopg

ROOT = Path('/task')
DSN = os.environ['ST16_DATABASE_URL']
DEADLINE = float(os.environ['ST16_SCHEMA_DEADLINE'])
EXPECTED = '7703332848834527266'


def expire(signum, frame):
    raise TimeoutError('ST16 schema deadline reached; inspect the transaction outcome before retry')


def main():
    params = psycopg.conninfo.conninfo_to_dict(DSN)
    if params.get('host') != '/socket' or params.get('dbname') != 'dentro':
        raise ValueError('ST16 requires the private candidate socket and database')
    inventory = json.loads((ROOT/'clone-inventory.json').read_text())
    checksums = json.loads((ROOT/'checksums-result.json').read_text())
    integrity = json.loads((ROOT/'amcheck.json').read_text())
    before = json.loads((ROOT/'inspection-before.json').read_text())
    manifest_sha = hashlib.sha256((ROOT/'clone-manifest.jsonl').read_bytes()).hexdigest()
    if not (inventory.get('complete') and inventory.get('manifest_sha256') == manifest_sha
            and checksums.get('exit') == 0 and checksums.get('system_identifier') == EXPECTED and checksums.get('manifest_sha256') == manifest_sha
            and integrity.get('complete') and integrity.get('system_identifier') == EXPECTED and integrity.get('manifest_sha256') == manifest_sha
            and before.get('complete') and before.get('scope') == 'full_candidate_baseline'
            and before.get('system_identifier') == EXPECTED and before.get('manifest_sha256') == manifest_sha
            and before.get('observation_origins') and before.get('table_counts') and before.get('private_state')
            and set(before.get('references', {})) == set(before.get('reference_tables_selected', []))):
        raise ValueError('Complete clone, checksums, integrity and baseline proofs are required')
    with psycopg.connect(DSN) as db:
        identity = db.execute("SELECT system_identifier::text,current_database(),inet_server_addr(),current_setting('data_directory') FROM pg_control_system()").fetchone()
        versions = [list(row) for row in db.execute('SELECT * FROM ingestion_schema_versions ORDER BY version')]
    if identity != (EXPECTED,'dentro',None,'/var/lib/postgresql/data') or versions != before['schema_versions']:
        raise ValueError('Candidate identity or baseline schema changed')
    if time.time() >= DEADLINE:
        raise TimeoutError('ST16 schema deadline already elapsed')
    signal.signal(signal.SIGALRM, expire)
    signal.alarm(max(1,int(DEADLINE-time.time())))
    from app.postgres import PostgresRepository
    started = time.monotonic()
    PostgresRepository(DSN)
    with psycopg.connect(DSN) as db:
        after = db.execute('SELECT max(version) FROM ingestion_schema_versions').fetchone()[0]
    result = {'complete':True,'system_identifier':EXPECTED,'before_max':max(row[0] for row in versions),
              'after_max':after,'seconds':time.monotonic()-started,'manifest_sha256':manifest_sha}
    (ROOT/'schema-result.json').write_text(json.dumps(result,sort_keys=True,indent=2)+'\n')
    print(json.dumps(result),flush=True)


if __name__ == '__main__':
    main()
