"""Check a pending portal against independently verified employer and gazette evidence."""
import json

from collectors.archive import read_public_archive
from .ingestion_issuer_links import literal_lead_current
from .ingestion_portal_edition import verify_portal_edition
from .ingestion_storage import identity


def evaluate_gazette_portal(repo, entry, result):
    """Retain an exact edition match without granting site-wide publisher authority."""
    if not isinstance(entry, dict) or not isinstance(result, dict):
        raise ValueError('Invalid gazette portal probe')
    discovery = entry.get('discovery_evidence')
    if not isinstance(discovery, dict) or discovery.get('method') != 'gazette_literal_competition_address':
        return None
    target_id = 'institution:' + entry['id']
    with repo.connection() as db:
        row = db.execute('SELECT payload FROM discovery_targets WHERE id=?', (target_id,)).fetchone()
    if row is None:
        return {'state': 'pending', 'reason': 'gazette_target_unavailable'}
    target = json.loads(row['payload'])
    if not literal_lead_current(repo, target):
        return {'state': 'pending', 'reason': 'gazette_lead_evidence_unavailable'}
    proof = target['gazette_lead']
    with repo.connection() as db:
        parent = db.execute('SELECT payload FROM registry_sources WHERE id=?', (proof['employer']['registry_id'],)).fetchone()
        grant = db.execute('SELECT workspace_id,resource_key FROM ingestion_resource_grants WHERE id=?', (proof['grant_id'],)).fetchone()
        workspace = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (grant['workspace_id'],)).fetchone() if grant else None
        raw = db.execute('''SELECT s.payload FROM ingestion_resource_state r JOIN resource_semantics s
            ON s.resource_key=r.resource_key AND s.generation=r.semantic_generation WHERE r.resource_key=?''',
            (grant['resource_key'],)).fetchone() if grant else None
    if (parent is None or json.loads(parent['payload']).get('authority_evidence', {}).get('method')
            not in ('archived_official_directory', 'archived_independent_issuer_directory')):
        return {'state': 'pending', 'reason': 'independent_directory_authority_unavailable'}
    if workspace is None or raw is None:
        return {'state': 'pending', 'reason': 'gazette_workspace_unavailable'}
    notice = json.loads(workspace['payload']).get('notice_id')
    article = json.loads(raw['payload']).get('text')
    return _verify_sample(entry, result, target, notice, article)


def _verify_sample(entry, result, target, notice, article):
    listing = result.get('listing_receipt', {}).get('pages', [])
    sample = result.get('listing_acquisition', {}).get('detail_sample')
    roots = [row for row in result.get('pages', []) if row.get('url') == entry['url'] and row.get('archive_key')]
    definition = entry.get('definition')
    if (not notice or not isinstance(article, str) or not isinstance(definition, dict)
            or len(roots) != 1 or len(listing) != 1 or not isinstance(sample, dict)):
        return {'state': 'pending', 'reason': 'portal_sample_or_edition_unavailable'}
    try:
        bodies = [read_public_archive(row['archive_key'], row['sha256'], 10 * 1024 * 1024)[1]
                  for row in (roots[0], listing[0], sample)]
        match = verify_portal_edition(target['gazette_lead']['employer']['name'], notice, article,
                                      entry['url'], bodies[0], definition, bodies[1], bodies[2])
    except (ValueError, KeyError, TypeError):
        return {'state': 'pending', 'reason': 'portal_sample_evidence_unavailable'}
    if match is None or match['detail_url'] != sample.get('url'):
        return {'state': 'pending', 'reason': 'portal_sample_does_not_match_edition'}
    def receipt(value):
        return {key: value[key] for key in ('url', 'archive_key', 'sha256')}
    return {'state': 'matched', 'reason': 'independent_directory_and_gazette_edition_match',
            'target_id': 'institution:' + entry['id'], 'target_fingerprint': identity(target),
            'directory_registry_id': target['gazette_lead']['employer']['registry_id'],
            'gazette_source_id': target['gazette_lead']['source_id'], 'gazette_record_key': target['gazette_lead']['record_key'],
            'gazette_record_revision': target['gazette_lead']['record_revision'], 'match': match,
            'root': receipt(roots[0]), 'listing': receipt(listing[0]), 'detail': receipt(sample)}


def portal_authority_proof(repo, entry, evidence):
    """Build an edition-limited authority proof from a verified independent portal match."""
    if not isinstance(entry, dict) or not isinstance(evidence, dict) or evidence.get('state') != 'matched':
        raise ValueError('Invalid matched portal evidence')
    from .ingestion_authority import _authority_fingerprint
    with repo.connection() as db:
        row = db.execute('SELECT payload FROM registry_sources WHERE id=?', (evidence['directory_registry_id'],)).fetchone()
    if row is None:
        raise ValueError('Missing independent issuer authority')
    return {'method': 'archived_gazette_portal_edition', 'parent_source_id': evidence['directory_registry_id'],
        'parent_authority_fingerprint': _authority_fingerprint(json.loads(row['payload'])),
        'record_source_id': evidence['gazette_source_id'], 'record_key': evidence['gazette_record_key'],
        'record_revision': evidence['gazette_record_revision'], 'target_id': evidence['target_id'],
        'target_fingerprint': evidence['target_fingerprint'], 'match': evidence['match'],
        'root': evidence['root'], 'listing': evidence['listing'], 'detail': evidence['detail'],
        'definition_hash': identity(entry['definition'])}


def verify_portal_authority(db, entry, proof):
    """Recheck the exact portal edition and its independent issuer before using the source."""
    from .ingestion_issuer_links import literal_lead_current_db
    row = db.execute('SELECT payload FROM discovery_targets WHERE id=?', (proof.get('target_id'),)).fetchone()
    if row is None:
        return None
    target = json.loads(row['payload'])
    if (identity(target) != proof.get('target_fingerprint') or target.get('registry_id') != entry.get('id')
            or target.get('initial_urls') != [entry.get('url')]
            or not literal_lead_current_db(db, target, exclude_registry=entry['id'])):
        return None
    lead = target['gazette_lead']
    if (lead['employer']['registry_id'] != proof.get('parent_source_id')
            or lead['source_id'] != proof.get('record_source_id') or lead['record_key'] != proof.get('record_key')
            or lead['record_revision'] != proof.get('record_revision')
            or identity(entry.get('definition', {})) != proof.get('definition_hash')):
        return None
    grant = db.execute('SELECT workspace_id,resource_key FROM ingestion_resource_grants WHERE id=?', (lead['grant_id'],)).fetchone()
    workspace = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (grant['workspace_id'],)).fetchone() if grant else None
    raw = db.execute('''SELECT s.payload FROM ingestion_resource_state r JOIN resource_semantics s
        ON s.resource_key=r.resource_key AND s.generation=r.semantic_generation WHERE r.resource_key=?''',
        (grant['resource_key'],)).fetchone() if grant else None
    if workspace is None or raw is None:
        return None
    try:
        receipts = [proof[key] for key in ('root', 'listing', 'detail')]
        if receipts[0]['url'] != entry['url'] or receipts[1]['url'] != entry['definition']['url']:
            return None
        bodies = [read_public_archive(value['archive_key'], value['sha256'], 10 * 1024 * 1024)[1] for value in receipts]
        match = verify_portal_edition(lead['employer']['name'], json.loads(workspace['payload'])['notice_id'],
            json.loads(raw['payload'])['text'], entry['url'], bodies[0], entry['definition'], bodies[1], bodies[2])
    except (ValueError, KeyError, TypeError, OSError):
        return None
    if match != proof.get('match') or match is None or receipts[2]['url'] != match['detail_url']:
        return None
    return proof['parent_source_id']
