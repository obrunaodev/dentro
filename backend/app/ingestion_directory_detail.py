"""Reconstruct an institution website from an archived directory row and detail page."""
import json
from collectors.archive import read_public_archive
from collectors.directory_details import directory_detail_website
from collectors.protocols import permitted_listing
from collectors.sources import LIMIT


def directory_snapshot_current(db, record, source_id, registry_id, lock=False):
    """Check that a two-page row belongs to the latest accepted directory snapshot."""
    if (not isinstance(record, dict) or not isinstance(source_id, str) or not source_id
            or not isinstance(registry_id, str) or not registry_id or type(lock) is not bool):
        raise ValueError('Invalid directory snapshot context')
    receipt = record.get('listing_evidence', {})
    if not isinstance(receipt, dict) or not isinstance(receipt.get('directory_detail'), dict):
        return False
    target_id = receipt.get('directory_target_id')
    if not isinstance(target_id, str) or not target_id:
        return False
    suffix = ' FOR SHARE' if lock and hasattr(db, 'raw') else ''
    policy = db.execute("SELECT payload FROM reference_datasets WHERE name='discovery_policy.json'" + suffix).fetchone()
    row = db.execute('SELECT payload,result FROM discovery_targets WHERE id=?' +
                     suffix, (target_id,)).fetchone()
    if policy is None or row is None or row['result'] is None:
        return False
    target, latest, settings = json.loads(row['payload']), json.loads(row['result']), json.loads(policy['payload'])
    if not all(isinstance(value, dict) for value in (target, latest, settings)):
        return False
    inventory = settings.get('official_directories')
    if not isinstance(inventory, list):
        return False
    directories = [item for item in inventory
                   if isinstance(item, dict) and item.get('id') == target.get('directory_id')]
    if len(directories) != 1:
        return False
    directory = directories[0]
    claim = record.get('authority_claim', {})
    if not isinstance(claim, dict):
        return False
    observations = latest.get('detail_observations')
    if not isinstance(observations, dict):
        return False
    detail = receipt['directory_detail']
    observed = observations.get(detail.get('url'))
    if not isinstance(observed, dict) or observed.get('state') != 'observed' or observed.get('sha256') != detail.get('sha256'):
        return False
    return (target.get('kind') == 'directory' and latest.get('handoff_state') == 'requested'
            and latest.get('source_id') == source_id and latest.get('registry_id') == registry_id
            and latest.get('sha256') == receipt.get('sha256')
            and directory.get('url') == receipt.get('url')
            and directory.get('typed_channel') == {'source_id': source_id, 'registry_id': registry_id}
            and directory.get('detail_reader') == receipt.get('directory_detail', {}).get('reader')
            and all(target.get(key) == directory.get(key) for key in ('jurisdiction', 'branch', 'state', 'municipality_id'))
            and all(target.get(key) == claim.get(key) for key in ('jurisdiction', 'branch', 'state', 'municipality_id')))


def derive_directory_detail(root, receipt, definition):
    """Bind one typed directory row to a matching, independently archived detail page."""
    if not isinstance(root, dict) or not isinstance(receipt, dict) or not isinstance(definition, dict):
        raise ValueError('Invalid two-page directory evidence')
    reader = definition.get('config', {}).get('directory_detail_reader')
    required = {'url', 'sha256', 'archive_key', 'reader', 'identity', 'website_url'}
    if (not isinstance(reader, dict) or not required <= receipt.keys() or receipt['reader'] != reader
            or root.get('url') != receipt['url'] or not permitted_listing(definition, receipt['url'])
            or not isinstance(root.get('institution'), str) or not root['institution'].strip()
            or root.get('record_type') in ('navigation', 'listing')):
        raise ValueError('Directory detail is not bound to the typed directory row')
    claim = root.get('authority_claim')
    expected = {'jurisdiction': definition['jurisdiction'], 'branch': definition['branch'],
                'state': definition['geography']['state'], 'municipality_id': definition['geography']['municipality_id']}
    if (not isinstance(claim, dict) or claim.get('publisher_role') != 'institution'
            or not isinstance(claim.get('institution_id'), str) or not claim['institution_id'].strip()
            or any(claim.get(key) != value for key, value in expected.items())):
        raise ValueError('Directory detail institution scope is missing or conflicting')
    _, detail = read_public_archive(receipt['archive_key'], receipt['sha256'], LIMIT)
    if receipt.get('encoding_evidence') is not None:
        from collectors.html_encoding import ArchivedHtmlBody
        detail = ArchivedHtmlBody(detail, receipt['encoding_evidence'])
    site, identity = directory_detail_website({'url': root['url'], 'label': root['institution']}, reader, detail)
    if site != receipt['website_url'] or identity != receipt['identity']:
        raise ValueError('Directory detail no longer matches the retained identity or website')
    field_evidence = {**root.get('field_evidence', {}), 'directory_detail': {
        'url': receipt['url'], 'sha256': receipt['sha256'], 'reader': reader,
        'identity': identity, 'website_url': site}}
    return {**root, 'url': site, 'field_evidence': field_evidence}
