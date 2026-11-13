"""Fence legacy derived publication against current immutable PDF decisions."""
import json
import re

from .ingestion_permissions import require_resource_permission
from .ingestion_routes import RouteChanged
from .page_validation_readers import required_policy, selected_pages
from .notice_details import canonical_notice_id
from .ingestion_employers import issuer_name_key
from .ingestion_resources import immutable_input
from .ingestion_units import isolated_act_pages


def opportunity_current(db, opportunity_id, expected=None, revision=None):
    """Authorize a legacy catalog projection from its retained original observation."""
    if not isinstance(opportunity_id, str) or not opportunity_id:
        raise ValueError('Invalid publication identity')
    if expected is not None and not isinstance(expected, dict) or revision is not None and type(revision) is not int:
        raise ValueError('Invalid publication snapshot')
    row = db.execute('SELECT payload FROM opportunities WHERE id=?', (opportunity_id,)).fetchone()
    if row is None:
        return False
    item = json.loads(row['payload'])
    if expected is not None and item != expected:
        return False
    if (item.get('verification') != 'automatic_evidence'
            or (item.get('details') or {}).get('ingestion_version') == 2):
        return True
    if revision is not None:
        latest = db.execute('SELECT MAX(id) FROM opportunity_versions WHERE opportunity_id=?',
                            (opportunity_id,)).fetchone()[0]
        if revision != (latest if latest is not None else 0):
            return False
    if item.get('observation_id') is None:
        return True
    evidence = db.execute('''SELECT source_runs.source_id,source_observations.payload
        FROM source_observations JOIN source_runs ON source_runs.id=source_observations.run_id
        WHERE source_observations.rowid=?''', (item['observation_id'],)).fetchone()
    identity = {'institution': item.get('institution'), 'notice_id': (item.get('details') or {}).get('notice_id')}
    return evidence is not None and observation_current(db, evidence['source_id'], json.loads(evidence['payload']), identity)


def observation_current(db, source_id, observation, identity=None):
    """Hold current decision and permission read fences through the caller's transaction."""
    if (not isinstance(source_id, str) or not isinstance(observation, dict)
            or identity is not None and not isinstance(identity, dict)):
        raise ValueError('Invalid publication observation')
    documents = observation.get('documents', [])
    if not isinstance(documents, list):
        return False
    enrolled = usable = False
    for document in documents:
        if not isinstance(document, dict):
            return False
        pages = document.get('pages', [])
        if not isinstance(pages, list):
            return False
        # Identity claims cannot become legacy evidence by losing or relabelling their hash.
        claimed = any(isinstance(p, dict) and isinstance(p.get('validation'), dict)
                      and any(k in p['validation'] for k in ('policy_id', 'candidate_id', 'decision_id'))
                      for p in pages)
        key = document.get('archive_key')
        archived = isinstance(key, str) and re.fullmatch(r'[a-z0-9_]+/[a-f0-9]{64}', key)
        digest = key.split('/')[1] if archived else document.get('sha256')
        if not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{64}', digest):
            if claimed:
                return False
            continue
        try:
            policy = required_policy(db, digest)
            if policy is None:
                if claimed:
                    return False
                continue  # Never-enrolled evidence retains its existing compatibility contract.
            enrolled = True
            if not archived:
                return False
            if not document.get('pages'):
                continue  # Unprocessed supplements cannot authorize or block the opening evidence.
            if document.get('sha256', digest) != digest or not _pages_current(db, document, digest, policy):
                return False
            if not _permission_current(db, source_id, digest, observation.get('_legacy_source_revision'), identity, document):
                return False
            usable = True
        except (RouteChanged, ValueError):
            return False
    return usable or not enrolled


def _pages_current(db, document, digest, policy):
    pages = document.get('pages', [])
    if not isinstance(pages, list) or not pages:
        return False
    if any(not isinstance(p, dict) or type(p.get('page')) is not int for p in pages):
        return False
    if len({p['page'] for p in pages}) != len(pages):
        return False
    decisions = selected_pages(db, digest, policy, 1, max(p['page'] for p in pages))
    isolated = document.get('act_isolated') or document.get('act_sha256') or document.get('kind') == 'gazette_act'
    for page in pages:
        decision = decisions.get(page['page'])
        validation = page.get('validation', {})
        if decision is None or decision['state'] != 'accepted' or not isinstance(validation, dict):
            return False
        if any(validation.get(key) != decision[key] for key in
               ('policy_id', 'candidate_id', 'decision_id', 'selection_generation')):
            return False
        text = page.get('text')
        current = decision['candidate']['text']
        if not isinstance(text, str) or not text.strip() or (text not in current if isolated else text != current):
            return False
    return True


def _permission_current(db, source_id, digest, expected_revision, identity, document):
    suffix = ' FOR SHARE' if hasattr(db, 'raw') else ''
    publisher = db.execute('SELECT authority_status,revision FROM registry_sources WHERE id=?' + suffix,
                           (source_id,)).fetchone()
    if expected_revision is not None and (publisher is None or publisher['revision'] != expected_revision):
        return False
    if publisher is None or publisher['authority_status'] not in ('approved', 'seeded'):
        return False
    # If these bytes have v2 ownership, preserve that exact permission contract rather
    # than treating an official host or a legacy classification as a substitute grant.
    rows = db.execute('''SELECT DISTINCT c.id,c.resource_key,c.unit_key,c.desired_generation,c.desired_input,
        w.payload AS workspace FROM contest_resources c
        JOIN contest_workspaces w ON w.id=c.workspace_id
        JOIN resource_versions v ON v.resource_key=c.resource_key
        JOIN ingestion_resource_grants g ON g.resource_key=c.resource_key AND g.workspace_id=c.workspace_id
            AND g.unit_key=c.unit_key WHERE v.digest=? AND g.source_id=? ORDER BY c.id LIMIT 129''',
        (digest, source_id)).fetchall()
    if len(rows) > 128:
        return False
    if not rows:
        owned = db.execute('''SELECT 1 FROM resource_versions v JOIN linked_resources r
            ON r.resource_key=v.resource_key WHERE v.digest=? AND r.source_id=? LIMIT 1''',
            (digest, source_id)).fetchone()
        return owned is None
    isolated = document.get('act_isolated') or document.get('act_sha256') or document.get('kind') == 'gazette_act'
    unit = document.get('unit_key') if isolated else document.get('unit_key', 'whole')
    for row in _matching_associations(rows, identity, unit):
        try:
            target = json.loads(row['desired_input'])
            require_resource_permission(db, target)
            pinned = immutable_input(db, row['resource_key'], target['semantic_generation'])
            if pinned['document']['sha256'] != digest:
                continue
            if unit != 'whole' and not _owned_pages_current(db, row, digest, document['pages']):
                continue
            return True
        except (RouteChanged, ValueError):
            continue
    return False


def _matching_associations(rows, identity, unit):
    notice = canonical_notice_id(identity.get('notice_id')) if identity is not None else None
    if notice is None or not identity.get('institution'):
        return []
    matches, institutions = [], set()
    for row in rows:
        workspace = json.loads(row['workspace'])
        if (row['unit_key'] != unit or workspace.get('identity_state') != 'confirmed'
                or not workspace.get('institution_id') or not workspace.get('institution')
                or notice != canonical_notice_id(workspace.get('notice_id'))
                or issuer_name_key(identity['institution']) != issuer_name_key(workspace['institution'])):
            continue
        matches.append(row)
        institutions.add(workspace['institution_id'])
    # Names are a bridge to existing canonical identities, never a reason to choose
    # between distinct institutions that happen to use the same name and edital number.
    return matches if len(institutions) == 1 else []


def _owned_pages_current(db, association, digest, pages):
    for page in pages:
        owned = isolated_act_pages(db, association['id'], association['desired_generation'], digest, page['page'], 1)
        if (not owned or owned[0]['page'] != page['page'] or page['text'] not in owned[0]['text']):
            return False
    return True
