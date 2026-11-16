"""Verify the separately labeled above-ceiling runtime-writer probe."""
import hashlib,json,os,sys
from pathlib import Path
import psycopg
sys.path.insert(0,'/proof'); sys.path.insert(0,'/proof/backend')
from app.observation_storage import load_observation
from tools.normalize_observations import MigrationRepository
ROOT=Path('/work'); f=json.loads((ROOT/'fixture.json').read_text()); p=json.loads((ROOT/'plan.json').read_text())
url=psycopg.conninfo.make_conninfo(os.environ['ST17_DATABASE_URL'],user='dentro_st17_migrator'); repo=MigrationRepository(url)
with repo.connection() as db:
    db.execute('SET TRANSACTION READ ONLY'); db.execute("SET LOCAL statement_timeout='5s'")
    parent=db.execute('SELECT source_id,status,result FROM source_runs WHERE id=?',(f['run_id'],)).fetchone()
    loaded=load_observation(db,f['observation_id'],f['source_id'])
    listing=db.execute('SELECT count(*) AS n FROM observation_listing_keys WHERE observation_id=? AND storage_generation=? AND original_sha256=?',(f['observation_id'],loaded.token.binding[1],f['raw_sha256'])).fetchone()['n']
    state=db.execute('SELECT cursor,revision FROM observation_storage_conversions WHERE migration_id=?',(p['migration_id'],)).fetchone()
if (parent['source_id']!=f['source_id'] or parent['status']!='partial' or json.loads(parent['result'])!={'st17_isolated_fixture':True} or
    f['observation_id']<=p['ceiling'] or loaded.token.run_id!=f['run_id'] or loaded.token.binding[0]!=2 or
    len(loaded.raw)!=f['raw_bytes'] or hashlib.sha256(loaded.raw).hexdigest()!=f['raw_sha256'] or listing!=1 or state['cursor']<5):
    raise ValueError('Above-ceiling fixture identity, content, listing or cursor check failed')
result={'complete':True,'observation_id':f['observation_id'],'run_id':f['run_id'],'ceiling':p['ceiling'],
        'raw_sha256':f['raw_sha256'],'raw_bytes':f['raw_bytes'],'storage_version':2,'listing_rows':listing,
        'cursor_at_check':state['cursor'],'revision_at_check':state['revision']}
with (ROOT/'fixture-initial-verified.json').open('x') as out: json.dump(result,out,sort_keys=True,indent=2); out.write('\n'); out.flush(); os.fsync(out.fileno())
print(json.dumps(result),flush=True)
