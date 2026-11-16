"""Inspect the held turn's bounded input layout without attempting a write."""
import importlib.util,json,os,time
from pathlib import Path
ROOT=Path('/work'); KEY='8600ded5ea8779d8ed5b4034e1d17d86220014d7a47d6cbcce7d9b275cffa853'
spec=importlib.util.spec_from_file_location('worker',ROOT/'st17_worker-v2.py'); w=importlib.util.module_from_spec(spec); spec.loader.exec_module(w)
repo=w.MigrationRepository(w.MIGRATOR); cursor,revision=w.cursor(repo)
proof=json.loads((ROOT/'retry1-rollback-proof.json').read_text())
if not proof['complete'] or (cursor,revision)!=(proof['cursor'],proof['revision']): raise ValueError('Stable held cursor required')
t=time.monotonic(); turn=w.prepare_conversion(repo,w.PLAN['migration_id'],w.PLAN['candidate_identity']['label'],w.PLAN['source_identity'],w.PLAN['policy_id'],cursor,seconds=115)
if turn.key!=KEY: raise ValueError('Held turn identity changed')
rows=[]
for item in turn.items:
    prepared=item['prepared']; content=prepared.content if prepared is not None else None
    rows.append({'id':item['receipt']['identity']['id'],'outcome':item['outcome'],
        'input_bytes':item['receipt']['identity']['input_bytes'],
        'slots':len(content.slots) if content is not None else None,
        'distinct_blobs':len(content.blobs) if content is not None else None,
        'literal_bytes':sum(blob.literal_bytes for blob in content.blobs) if content is not None else None})
result={'turn_key':KEY,'cursor':cursor,'revision':revision,'input_bytes':turn.input_bytes,
        'prepare_seconds':time.monotonic()-t,'rows':rows,'write_attempted':False}
with (ROOT/'held-turn-layout.json').open('x') as f: json.dump(result,f,sort_keys=True,indent=2); f.write('\n'); f.flush(); os.fsync(f.fileno())
print(json.dumps(result),flush=True)
