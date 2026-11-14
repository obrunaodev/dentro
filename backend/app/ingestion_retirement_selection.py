"""Derive non-authorizing retirement selections from authenticated frozen evidence."""
import json
import time

from .ingestion_manifest_registry import owner_only,private_manifest,_metadata
from .ingestion_migration_assessment import assess_candidate
from .ingestion_migration_destination import assess_destination,_association_destination
from .ingestion_resources import immutable_input
from .ingestion_routes import _lock_routes
from .ingestion_storage import canonical_workspace,encode,identifier,identity,locked_row,transaction

SUPPORTED_KINDS=('contest_attach','document_link_attach')
DOMAINS=('catalog-publication','shared-resources')


def _destination_proof(db,assessment,destination,allow_paused=False):
    if destination.get('disposition')!='destination_evidenced':
        return None,destination.get('reason','destination_requires_rebinding')
    proof=destination['destination']
    grant=db.execute('SELECT * FROM ingestion_resource_grants WHERE id=?',(proof['grant_id'],)).fetchone()
    # As in begin_association, acquire permission/evidence locks before workspace/resource locks.
    if grant is None or _association_destination(db,dict(grant),allow_paused) is None:
        return None,'destination_no_longer_current'
    workspace=canonical_workspace(db,proof['workspace_id'])
    if workspace!=proof['workspace_id']:return None,'workspace_identity_changed'
    locked_row(db,'ingestion_resource_state','resource_key',proof['resource_key'])
    association=locked_row(db,'contest_resources','id',proof['association_id'])
    grant=db.execute('SELECT * FROM ingestion_resource_grants WHERE id=?'+(' FOR SHARE' if hasattr(db,'raw') else ''),
                     (proof['grant_id'],)).fetchone()
    active=_association_destination(db,dict(grant),allow_paused) if grant is not None else None
    if active is None:
        return None,'destination_no_longer_current'
    if (any(proof.get(key)!=value for key,value in active.items())
            or grant['record_key']!=proof['record_key'] or grant['record_revision']!=proof['record_revision']):
        return None,'destination_changed_during_assessment'
    origin=db.execute('''SELECT o.resource_key,o.observation_id,s.source_id FROM linked_resource_origins o
        JOIN source_observations p ON p.rowid=o.observation_id JOIN source_runs s ON s.id=p.run_id
        WHERE o.origin_key=?'''+(' FOR SHARE OF o,p,s' if hasattr(db,'raw') else ''),
        (assessment['payload']['origin_key'],)).fetchone()
    if (origin is None or origin['resource_key']!=proof['resource_key']
            or origin['observation_id']!=destination['observation_id'] or origin['source_id']!=destination['source_id']):
        return None,'origin_changed_during_assessment'
    edge={'legacy_origin_key':assessment['payload']['origin_key'],'source_id':destination['source_id'],
          'observation_id':destination['observation_id'],'record_key':proof['record_key'],'record_revision':proof['record_revision']}
    provenance=db.execute('SELECT payload FROM resource_provenance WHERE association_id=? AND edge_key=?'+
                         (' FOR SHARE' if hasattr(db,'raw') else ''),
                         (proof['association_id'],identity(edge))).fetchone()
    if provenance is None or json.loads(provenance['payload'])!=edge:
        return None,'origin_provenance_not_retained'
    desired=json.loads(association['desired_input'])
    return {**proof,'provenance_key':identity(edge),'input_identity':identity(desired),
            'immutable_input_identity':identity(immutable_input(db,proof['resource_key'],desired['semantic_generation'])),
            'grant_identity':identity(dict(grant))},'current_executable_destination_and_origin'


def assess_selection(repo,registration_id,candidate_id):
    """Persist a versioned inspection receipt; this operation never authorizes or cancels work."""
    identifier(registration_id);identifier(candidate_id);owner_only(repo)
    with repo.connection() as db:
        registered=db.execute('SELECT * FROM ingestion_registered_manifests WHERE id=?',(registration_id,)).fetchone()
    if registered is None or registered['format_version']!=1:
        raise ValueError('Unknown registered manifest version or identity')
    selected=json.loads(registered['candidates'])['ids']
    expected=identity({'version':1,'digest':registered['digest'],'snapshot':registered['snapshot_id'],'candidates':selected})
    if registration_id!=expected:raise ValueError('Registered manifest identity mismatch')
    if candidate_id not in selected:
        raise ValueError('Candidate absent from frozen selection')
    with private_manifest(registered['artifact_path']) as (path,digest,manifest):
        if digest!=registered['digest']:raise ValueError('Registered manifest digest mismatch')
        metadata=_metadata(manifest,registered['snapshot_id'])
        if metadata['source_snapshot']!=registered['source_snapshot'] or metadata['upper_id']!=registered['upper_id']:
            raise ValueError('Registered manifest header mismatch')
        pair=manifest.execute('SELECT retained_id FROM duplicates WHERE id=?',(candidate_id,)).fetchone()
        kept=pair[0] if pair is not None else None
        frozen={row['id']:json.loads(row['original']) for row in manifest.execute('SELECT id,original FROM jobs WHERE id IN (?,?)',(candidate_id,kept))}
        with repo.connection() as db:
            rows={row['id']:dict(row) for row in db.execute('SELECT * FROM worker_jobs WHERE id IN (?,?)',(candidate_id,kept))}
        if frozen[candidate_id]['kind'] not in SUPPORTED_KINDS:
            preliminary={'disposition':'deferred','retirement_authorized':False,'reason':'unsupported_job_kind'}
        else:
            preliminary=assess_candidate(path,registered['snapshot_id'],candidate_id,rows.get(candidate_id,{}),rows.get(kept,{}),{},require_transition=False)
        destination=(assess_destination(repo,preliminary) if preliminary['disposition']=='requires_destination_proof'
                     else {'disposition':'deferred','reason':preliminary['reason']})
        return _store_selection(repo,dict(registered),candidate_id,kept,preliminary,destination,rows,frozen)


def _store_selection(repo,registration,candidate,kept,preliminary,destination,originals,frozen):
    try:
        payload=json.loads(frozen[candidate]['payload'])
    except (ValueError,TypeError):
        payload={}
    if not isinstance(payload,dict):payload={}
    routes=list(DOMAINS)
    if destination.get('source_id'):routes.append('source:'+destination['source_id'])
    with transaction(repo) as db:
        _lock_routes(db,routes)
        epochs={}
        for route in routes:
            row=db.execute('SELECT mode,epoch FROM ingestion_routes WHERE id=?',(route,)).fetchone()
            epochs[route]=dict(row) if row is not None else None
        proof,reason=(None,destination.get('reason','replacement_not_proven'))
        disposition='deferred'
        if any(value is None for value in epochs.values()):
            reason='route_state_missing'
        elif preliminary['disposition']=='requires_destination_proof':
            proof,reason=_destination_proof(db,preliminary,destination)
            disposition='replacement_proven' if proof is not None else 'replacement_required'
        # Old queue rows are locked last, after route/workspace/resource/provenance proof.
        rows={row['id']:dict(row) for row in db.execute('SELECT * FROM worker_jobs WHERE id IN (?,?) ORDER BY id'+
             (' FOR UPDATE' if hasattr(db,'raw') else ''),(candidate,kept))}
        if rows!=originals:
            proof=None;reason='original_rows_changed_during_assessment';disposition='deferred'
        receipt={'format_version':1,'proof_revision':1,'manifest_id':registration['id'],'candidate_id':candidate,
            'snapshot_id':registration['snapshot_id'],'manifest_digest':registration['digest'],
            'source_snapshot':registration['source_snapshot'],'upper_id':registration['upper_id'],
            'original_identity':identity(frozen[candidate]),'representative_id':kept,
            'representative_identity':identity(frozen[kept]) if kept is not None else None,
            'disposition':disposition,'reason':reason,'kind':frozen[candidate]['kind'],
            'origin_resource':{key:payload.get(key) for key in ('origin_key','resource_key')},
            'destination':proof,'captured_routes':epochs,
            'retirement_authorized':False}
        key=identity(receipt)
        db.execute('INSERT INTO ingestion_retirement_selections VALUES (?,?,?,?,?,?,?) ON CONFLICT DO NOTHING',
            (key,registration['id'],candidate,1,disposition,encode(receipt),int(time.time())))
    return {'selection_id':key,**receipt}
