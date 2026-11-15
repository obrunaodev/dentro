"""Fingerprint all existing candidate rows and observation origins, without exporting values."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import hashlib
import json
import os
import threading
import time

import psycopg
from psycopg import sql

ROOT = Path('/task')
OUT = ROOT / 'full-baseline-20261115T2232'
DEADLINE = 1794784320
LOCK = threading.Lock()
DSN = os.environ['ST16_DATABASE_URL']


def connect():
    remaining = max(1000, int((DEADLINE - time.time() - 10) * 1000))
    return psycopg.connect(psycopg.conninfo.make_conninfo(DSN, options=f'-c default_transaction_read_only=on -c statement_timeout={remaining}'), autocommit=True)


def save(state):
    with LOCK:
        tmp = OUT / 'checkpoint.tmp'
        tmp.write_text(json.dumps(state, sort_keys=True, indent=2) + '\n')
        os.replace(tmp, OUT / 'checkpoint.json')


def fingerprint(db, query):
    count = total = xor = 0
    with db.cursor().copy(query) as copy:
        for chunk in copy:
            value = int.from_bytes(hashlib.sha256(chunk).digest(), 'big')
            count += 1
            total = (total + value) % (1 << 256)
            xor ^= value
    return {'rows':count,'sha256_sum_mod_2_256':f'{total:064x}','sha256_xor':f'{xor:064x}'}


def scan(item, state):
    table, columns = item
    if time.time() >= DEADLINE - 30:
        return
    with connect() as db:
        projection = sql.SQL(',').join(sql.Identifier(c) for c in columns)
        query = sql.SQL('COPY (SELECT row_to_json(t)::text FROM (SELECT {} FROM {}) t) TO STDOUT').format(projection,sql.Identifier('public',table))
        result = fingerprint(db, query)
    with LOCK:
        state['tables'][table]['fingerprint'] = result
    save(state)
    print(json.dumps({'table':table,'rows':result['rows']}),flush=True)


def main():
    if time.time() >= DEADLINE - 30:
        raise ValueError('Deadline already elapsed')
    if psycopg.conninfo.conninfo_to_dict(DSN).get('host') != '/socket':
        raise ValueError('Unexpected database socket')
    with connect() as db:
        identity = db.execute("SELECT system_identifier::text,current_database(),inet_server_addr(),current_setting('data_directory') FROM pg_control_system()").fetchone()
        if identity != ('7703332848834527266','dentro',None,'/var/lib/postgresql/data'):
            raise ValueError('Unexpected candidate identity')
        columns = db.execute("""SELECT c.relname,a.attname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            JOIN pg_attribute a ON a.attrelid=c.oid WHERE n.nspname='public' AND c.relkind IN ('r','p')
            AND a.attnum>0 AND NOT a.attisdropped ORDER BY c.relname,a.attnum""").fetchall()
    tables = {}
    for table,column in columns:
        tables.setdefault(table,[]).append(column)
    OUT.mkdir(exist_ok=False)
    state = {'complete':False,'system_identifier':identity[0], 'manifest_sha256':hashlib.sha256((ROOT/'clone-manifest.jsonl').read_bytes()).hexdigest(),
             'script_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
             'method':'SHA-256 of each PostgreSQL COPY text record containing row_to_json of the recorded ordered projection; sum modulo 2^256 and XOR',
             'tables':{t:{'columns':c} for t,c in tables.items()},'observation_origins':None}
    save(state)
    ordered = sorted(tables.items(),key=lambda p:(p[0]!='source_observations',p[0]))
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(scan, item, state) for item in ordered]
        for future in as_completed(futures):
            try:
                future.result()
            except Exception as exc:
                print(json.dumps({'error':type(exc).__name__,'detail':str(exc)}),flush=True)
    if time.time() < DEADLINE-30:
        with connect() as db:
            origin = fingerprint(db, 'COPY (SELECT o.id,o.run_id,r.source_id FROM source_observations o LEFT JOIN source_runs r ON r.id=o.run_id) TO STDOUT')
            origin['missing_runs'] = db.execute('SELECT count(*) FROM source_observations o LEFT JOIN source_runs r ON r.id=o.run_id WHERE r.id IS NULL').fetchone()[0]
        state['observation_origins'] = origin
    state['complete'] = bool(state['observation_origins']) and all('fingerprint' in v for v in state['tables'].values())
    save(state)
    print(json.dumps({'complete':state['complete'],'fingerprinted':sum('fingerprint' in x for x in state['tables'].values()),'tables':len(tables)}),flush=True)


if __name__ == '__main__':
    main()
