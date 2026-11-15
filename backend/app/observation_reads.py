"""Select bounded observation metadata before verified full or review-only hydration."""
import json

from .observation_content import StorageCodecError, storage_policy
from .observation_semantics import CANONICAL_POLICY, semantic_fingerprint
from .observation_storage import load_observation, load_review_payload

_BATCH = 128
_MAX = storage_policy()[1]['maximum_record_bytes']


def _candidates(db, before, run_id, limit):
    conditions, params = [], []
    if before is not None:
        conditions.append('o.id<?'); params.append(before)
    if run_id is not None:
        conditions.append('o.run_id=?'); params.append(run_id)
    where = ' WHERE '+' AND '.join(conditions) if conditions else ''
    return db.execute('''WITH candidates AS MATERIALIZED (
        SELECT o.id,o.run_id,r.source_id,o.payload_storage_version,o.original_payload_sha256,
            k.original_sha256,k.semantic_sha256 FROM source_observations o
        JOIN source_runs r ON r.id=o.run_id LEFT JOIN observation_listing_keys k ON k.observation_id=o.id
            AND k.storage_generation=o.payload_storage_generation AND k.canonical_policy=?'''+where+'''
        ORDER BY o.id DESC LIMIT ?)
        SELECT c.*,CASE WHEN c.semantic_sha256 IS NOT NULL THEN c.original_sha256
            WHEN c.payload_storage_version=2 THEN c.original_payload_sha256
            WHEN octet_length(o.payload)<=? THEN encode(sha256(convert_to(o.payload,'UTF8')),'hex')
            ELSE NULL END AS raw_identity FROM candidates c JOIN source_observations o ON o.id=c.id
        ORDER BY c.id DESC''', (CANONICAL_POLICY,*params,limit,_MAX)).fetchall()


def _payload(db,row):
    loaded = load_observation(db,row['id'],row['source_id'])
    if row['raw_identity'] is not None and loaded.token.original_sha256 != row['raw_identity']:
        raise StorageCodecError('storage_changed','Observation identity changed after metadata selection')
    payload = json.loads(loaded.raw)
    semantic = semantic_fingerprint(payload)
    if row['semantic_sha256'] is not None and row['semantic_sha256'] != semantic:
        raise StorageCodecError('storage_integrity_error','Observation semantic key differs from verified content')
    return payload,semantic


def observation_list(repo,run_id=None):
    """Preserve the 5000-candidate/500-result listing and exact source-specific Python JSON equivalence."""
    if run_id is not None and type(run_id) is not int:
        raise ValueError('Invalid observation run identifier')
    seen,raw_seen,result = set(),{},[]
    examined,before = 0,None
    with repo.connection() as db:
        db.execute('BEGIN')
        while examined<5000:
            rows = _candidates(db,before,run_id,min(_BATCH,5000-examined))
            if not rows:break
            for row in rows:
                examined += 1
                identity = (row['source_id'],row['raw_identity'])
                semantic = row['semantic_sha256']
                if semantic is None and row['raw_identity'] is not None:
                    semantic = raw_seen.get(identity)
                if run_id is None and semantic is not None and (row['source_id'],semantic) in seen:
                    continue
                payload,semantic = _payload(db,row)
                raw_seen[identity] = semantic
                if run_id is None and (row['source_id'],semantic) in seen:
                    continue
                seen.add((row['source_id'],semantic))
                # Source JSON can contain its own IDs; review cursors and actions use event identity.
                result.append({**payload,'id':row['id'],'run_id':row['run_id']})
                if len(result)==500:return result
            before = rows[-1]['id']
    return result


def observation(repo,observation_id):
    """Hydrate the unchanged single-observation DTO through the canonical storage reader."""
    with repo.connection() as db:
        db.execute('BEGIN')
        row = db.execute('''SELECT o.id,o.run_id,r.source_id FROM source_observations o
            JOIN source_runs r ON r.id=o.run_id WHERE o.id=?''',(observation_id,)).fetchone()
        if row is None:return None
        payload = json.loads(load_observation(db,row['id'],row['source_id']).raw)
        return {**payload,'id':row['id'],'run_id':row['run_id']}


def review_page(repo,before_id,limit,run_id):
    """Keep review pagination and returned document/act text without fetching omitted page bodies."""
    conditions,params = [],[]
    if before_id is not None:
        conditions.append('o.id<?');params.append(before_id)
    if run_id is not None:
        conditions.append('o.run_id=?');params.append(run_id)
    where = ' WHERE '+' AND '.join(conditions) if conditions else ''
    with repo.connection() as db:
        db.execute('BEGIN')
        rows = db.execute('''SELECT o.id,o.run_id,r.source_id FROM source_observations o
            JOIN source_runs r ON r.id=o.run_id'''+where+' ORDER BY o.id DESC LIMIT ?',(*params,limit+1)).fetchall()
        items = [{**load_review_payload(db,r['id'],r['source_id']),'id':r['id'],'run_id':r['run_id']} for r in rows[:limit]]
    return {'items':items,'next_cursor':items[-1]['id'] if len(rows)>limit else None}
