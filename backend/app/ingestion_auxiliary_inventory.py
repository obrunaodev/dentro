"""Retain exact PDF links from a current institution-bound auxiliary event."""
import json
from urllib.parse import urlsplit

from .ingestion_inventory import _retain_grant, _retain_inventory_item, _schedule_owned_work
from .ingestion_resources import register_resource


def retain_auxiliary_inventory(db, repo, context, workspace):
    """Grant only literal PDF variants in the replayed current event record."""
    record = context['record']
    grants = []
    for ordinal, link in enumerate(record['observed_links']):
        url = link['url']
        if not urlsplit(url).path.casefold().endswith('.pdf'):
            continue
        resource = register_resource(repo, context['source_id'], url, connection=db)
        evidence = {'auxiliary_event': {'ordinal': ordinal, 'semantic_digest': record['record_locator']['semantic_digest']}}
        grant = _retain_grant(db, context, workspace, resource, 'whole', 'container', evidence, url)
        publication = {**record, 'title': link['label']}
        _retain_inventory_item(db, workspace, publication, resource, 'whole', url, grant)
        _schedule_owned_work(db, repo, context, workspace, resource, 'whole', grant, evidence, 'container', url)
        grants.append(grant)
    return grants


def auxiliary_grant_current(db, grant, proof, context):
    """Recheck the event membership, exact link and edition before using a grant."""
    evidence = proof['evidence'].get('auxiliary_event')
    if not isinstance(evidence, dict) or set(evidence) != {'ordinal', 'semantic_digest'}:
        return False
    record = context['record']
    ordinal = evidence['ordinal']
    if (context['definition']['config'].get('record_reader', {}).get('mode') != 'auxiliary_event'
            or type(ordinal) is not int or not 0 <= ordinal < len(record['observed_links'])
            or record['observed_links'][ordinal]['url'] != proof['url']
            or record['record_locator'].get('semantic_digest') != evidence['semantic_digest']
            or not urlsplit(proof['url']).path.casefold().endswith('.pdf')):
        return False
    from .ingestion_auxiliary_admission import auxiliary_admission
    from .ingestion_storage import canonical_workspace
    decision = auxiliary_admission(db, context)
    row = db.execute('SELECT workspace_id FROM workspace_record_links WHERE source_id=? AND record_key=? AND revision=?',
                     (grant['source_id'], grant['record_key'], grant['record_revision'])).fetchone()
    if (row is None or canonical_workspace(db, row['workspace_id']) != canonical_workspace(db, grant['workspace_id'])
            or decision['parent_workspace_id'] != canonical_workspace(db, grant['workspace_id'])):
        return False
    workspace = db.execute('SELECT payload FROM contest_workspaces WHERE id=?',
                           (canonical_workspace(db, grant['workspace_id']),)).fetchone()
    return workspace is not None and json.loads(workspace['payload']).get('notice_id') == decision['notice_id']
