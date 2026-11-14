"""Authenticate a bounded frozen selection before taking any cutover locks."""
import json
from .ingestion_manifest_registry import private_manifest,_metadata
from .ingestion_storage import identity,identifier


def retirement_input(repo,registration_id):
    """Read one owner registration and verify its immutable manifest and exact candidate membership."""
    identifier(registration_id)
    with repo.connection() as db:
        row=db.execute('SELECT * FROM ingestion_registered_manifests WHERE id=?',(registration_id,)).fetchone()
    if row is None or row['format_version']!=1:raise ValueError('Unknown registered manifest')
    registered=dict(row);selected=json.loads(row['candidates'])['ids']
    if (not isinstance(selected,list) or not 1<=len(selected)<=1000
            or any(not isinstance(key,str) for key in selected) or len(set(selected))!=len(selected)
            or registration_id!=identity({'version':1,'digest':row['digest'],'snapshot':row['snapshot_id'],'candidates':selected})):
        raise ValueError('Registered retirement selection identity mismatch')
    with private_manifest(row['artifact_path']) as (_,digest,manifest):
        meta=_metadata(manifest,row['snapshot_id'])
        if digest!=row['digest'] or any(meta[key]!=row[key] for key in ('source_snapshot','upper_id')):
            raise ValueError('Registered retirement manifest changed')
        members=[]
        for candidate in sorted(selected):
            original=manifest.execute('SELECT original FROM jobs WHERE id=?',(candidate,)).fetchone()
            if original is None:raise ValueError('Candidate absent from frozen manifest')
            pair=manifest.execute('SELECT retained_id FROM duplicates WHERE id=?',(candidate,)).fetchone()
            kept=pair[0] if pair is not None else None
            representative=manifest.execute('SELECT original FROM jobs WHERE id=?',(kept,)).fetchone()
            if kept in selected:raise ValueError('Representative cannot be retired by the same selection')
            original=json.loads(original[0])
            members.append({'candidate_id':candidate,'representative_id':kept,'kind':original['kind'],
                'original_identity':identity(original),
                'representative_identity':identity(json.loads(representative[0])) if representative is not None else None})
    return registered,members
