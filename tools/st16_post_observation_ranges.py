"""Checkpoint full observation values and origin identities in fixed ID ranges."""
import importlib.util
from pathlib import Path
import hashlib
import json
import os
import time
from psycopg import sql

spec = importlib.util.spec_from_file_location('baseline', Path(__file__).with_name('st16_full_baseline.py'))
baseline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(baseline)
ROOT = Path('/task')
OUT = ROOT/'post-schema-observation-ranges'
DEADLINE = float(os.environ['ST16_INSPECT_DEADLINE'])
baseline.DEADLINE = DEADLINE
WIDTH = 10000
MODULUS = 1 << 256


def save(state):
    tmp = OUT/'checkpoint.tmp'
    with tmp.open('w') as f:
        json.dump(state,f,sort_keys=True,indent=2)
        f.write('\n'); f.flush(); os.fsync(f.fileno())
    os.replace(tmp,OUT/'checkpoint.json')
    fd = os.open(OUT,os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)


def scan(db, query, origin=False):
    count=total=xor=missing=0
    with db.cursor().copy(query) as copy:
        for chunk in copy:
            row = bytes(chunk)
            if origin:
                value = int.from_bytes(hashlib.sha256(row).digest(),'big')
                missing += row.endswith(b'\t1\n')
            else:
                encoded = row.rstrip(b'\n')
                if len(encoded) != 64:
                    raise ValueError('Invalid PostgreSQL record digest')
                value = int(encoded,16)
            count += 1; total = (total+value)%MODULUS; xor ^= value
    result = {'rows':count,'sha256_sum_mod_2_256':f'{total:064x}','sha256_xor':f'{xor:064x}'}
    if origin: result['missing_runs'] = missing
    return result


def combine(ranges,key):
    parts=[item[key] for item in ranges]
    result={'rows':sum(x['rows'] for x in parts),
            'sha256_sum_mod_2_256':f'{sum(int(x["sha256_sum_mod_2_256"],16) for x in parts)%MODULUS:064x}',
            'sha256_xor':f'{xor_all(int(x["sha256_xor"],16) for x in parts):064x}'}
    if key=='origin': result['missing_runs']=sum(x['missing_runs'] for x in parts)
    return result


def xor_all(values):
    value=0
    for item in values: value ^= item
    return value


def range_bounds(lower, upper):
    return [(lo, min(lo + WIDTH - 1, upper)) for lo in range(lower, upper + 1, WIDTH)]


def main():
    with baseline.connect() as db:
        identity=db.execute("SELECT system_identifier::text,current_database(),inet_server_addr(),current_setting('data_directory') FROM pg_control_system()").fetchone()
        if identity != ('7703332848834527266','dentro',None,'/var/lib/postgresql/data'):
            raise ValueError('Unexpected target')
        pk=db.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid='public.source_observations'::regclass AND contype='p'").fetchone()
        run_pk=db.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid='public.source_runs'::regclass AND contype='p'").fetchone()
        if pk != ('PRIMARY KEY (id)',) or run_pk != ('PRIMARY KEY (id)',):
            raise ValueError('Expected unique non-null IDs')
        bounds=db.execute('SELECT min(id),max(id),count(*) FROM public.source_observations').fetchone()
        types=db.execute("SELECT a.attname,format_type(a.atttypid,a.atttypmod) FROM pg_attribute a WHERE a.attrelid='public.source_observations'::regclass AND a.attnum>0 AND NOT a.attisdropped AND a.attname IN ('id','run_id','payload') ORDER BY a.attnum").fetchall()
        if [r[0] for r in types] != ['id','run_id','payload']:
            raise ValueError('Unexpected observation columns')
        versions=db.execute('SELECT version FROM ingestion_schema_versions ORDER BY version').fetchall()
        fingerprint=db.execute('SELECT fingerprint FROM application_schema_state WHERE id=1').fetchone()[0]
        if versions[-1][0]!=67 or fingerprint!='c37cc9aca58ef311940a87dd61dacb53a11df789b6d4c03d4d1f2e9092e9aac5': raise ValueError('Unqualified post-schema state')
    before=json.loads((ROOT/'observation-ranges-20261115T2240/checkpoint.json').read_text())
    schema_result=json.loads((ROOT/'resume-schema-result.json').read_text())
    manifest=hashlib.sha256((ROOT/'clone-manifest.jsonl').read_bytes()).hexdigest()
    if (not schema_result['committed'] or schema_result['system_identifier']!=identity[0] or schema_result['manifest_sha256']!=manifest or
        not before['complete'] or before['system_identifier']!=identity[0] or before['manifest_sha256']!=manifest or
        before['types'] != [list(row) for row in types] or before['value_protocol']!='PostgreSQL 16 sha256(record_send(ROW(id,run_id,payload))) for original typed columns; sum modulo 2^256 and XOR'):
        raise ValueError('Missing matching committed schema or pre-schema value proof')
    lower,upper,count=bounds
    if list(bounds) != [before['bounds']['min'],before['bounds']['max'],before['bounds']['count']]: raise ValueError('Observation bounds changed')
    if lower is None or upper is None or count <= 0:
        raise ValueError('Expected nonempty observation data')
    expected_ranges=range_bounds(lower,upper)
    bindings={'before_sha256':hashlib.sha256((ROOT/'observation-ranges-20261115T2240/checkpoint.json').read_bytes()).hexdigest(),
              'schema_result_sha256':hashlib.sha256((ROOT/'resume-schema-result.json').read_bytes()).hexdigest(),
              'script_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    if OUT.exists():
        state=json.loads((OUT/'checkpoint.json').read_text())
        if (any(state.get(key)!=value for key,value in bindings.items()) or state['system_identifier']!=identity[0] or
            state['manifest_sha256']!=manifest or state['schema_versions']!=[list(row) for row in versions] or
            [(x['lower_inclusive'],x['upper_inclusive']) for x in state['ranges']]!=expected_ranges):
            raise ValueError('Existing post-schema range checkpoint identity mismatch')
        items=state['ranges']
    else:
        OUT.mkdir()
        items=[{'lower_inclusive':lo,'upper_inclusive':hi} for lo,hi in expected_ranges]
        state={'complete':False,'system_identifier':identity[0], 'manifest_sha256':manifest,
            **bindings, 'types':types,'schema_versions':versions,
            'bounds':{'min':lower,'max':upper,'count':count},'range_width':WIDTH,
            'value_protocol':'PostgreSQL 16 sha256(record_send(ROW(id,run_id,payload))) for original typed columns; sum modulo 2^256 and XOR',
            'origin_protocol':'SHA-256 of each COPY text row (o.id,o.run_id,r.source_id,missing-run flag), with LEFT JOIN; sum modulo 2^256 and XOR',
            'ranges':items}
        save(state)
    with baseline.connect() as db:
        for item in items:
            if time.time()>=DEADLINE-30: break
            lo,hi=item['lower_inclusive'],item['upper_inclusive']
            if 'values' not in item:
                values=sql.SQL('COPY (SELECT encode(sha256(record_send(ROW(id,run_id,payload))),\'hex\') FROM public.source_observations WHERE id >= {} AND id <= {}) TO STDOUT').format(sql.Literal(lo),sql.Literal(hi))
                item['values']=scan(db,values); save(state)
            if time.time()>=DEADLINE-30: break
            if 'origin' not in item:
                origins=sql.SQL('COPY (SELECT o.id,o.run_id,r.source_id,CASE WHEN r.id IS NULL THEN 1 ELSE 0 END FROM public.source_observations o LEFT JOIN public.source_runs r ON r.id=o.run_id WHERE o.id >= {} AND o.id <= {}) TO STDOUT').format(sql.Literal(lo),sql.Literal(hi))
                item['origin']=scan(db,origins,True); save(state)
            if 'unexpected_defaults' not in item:
                defaults=sql.SQL('SELECT count(*) FROM public.source_observations WHERE id >= {} AND id <= {} AND (payload_storage_version IS DISTINCT FROM 1 OR payload_storage_generation IS DISTINCT FROM 0 OR payload_storage_policy_id IS NOT NULL OR original_payload_sha256 IS NOT NULL OR payload_projection_sha256 IS NOT NULL OR payload_snapshot_id IS NOT NULL)').format(sql.Literal(lo),sql.Literal(hi))
                item['unexpected_defaults']=db.execute(defaults).fetchone()[0]; save(state)
            if item['values']['rows'] != item['origin']['rows']:
                raise ValueError('Range origin count mismatch')
            print(json.dumps({'lower':lo,'upper':hi,'rows':item['values']['rows']}),flush=True)
        if all('values' in x and 'origin' in x and 'unexpected_defaults' in x for x in items):
            after=db.execute('SELECT min(id),max(id),count(*) FROM public.source_observations').fetchone()
            after_versions=db.execute('SELECT version FROM ingestion_schema_versions ORDER BY version').fetchall()
            if after != bounds or after_versions != versions:
                raise ValueError('Candidate changed during scan')
            value_total=combine(items,'values'); origin_total=combine(items,'origin')
            if value_total['rows'] != count or origin_total['rows'] != count:
                raise ValueError('Partition counts do not match table count')
            if value_total != before['values'] or origin_total != before['origin'] or any(x['unexpected_defaults'] for x in items): raise ValueError('Observation values, origins or defaults changed')
            state.update(values=value_total,origin=origin_total,complete=True)
    save(state)
    print(json.dumps({'complete':state['complete'],'completed_ranges':sum('values' in x and 'origin' in x for x in items),'total_ranges':len(items)}),flush=True)


if __name__ == '__main__': main()
