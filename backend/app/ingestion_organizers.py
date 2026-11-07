"""Bind organizer pages to one concurso through current institutional publication evidence."""
import json

from collectors.authority import configured_publisher_roots, link_authority
from collectors.protocols import permitted_listing
from .ingestion_authority import qualified_definition
from .ingestion_record_context import require_record_context
from .ingestion_routes import RouteChanged
from .ingestion_storage import canonical_workspace, encode, identity
from .notice_details import canonical_notice_id, notice_identifier


def retain_organizer_link(db, context, workspace, link, ordinal):
    """Retain an exact organizer-page edge, never a grant for its host or national listing."""
    from .ingestion_container import edition_relationship
    from .ingestion_employers import resolve_employer
    if not isinstance(context, dict) or not isinstance(workspace, dict) or not isinstance(link, dict) or type(ordinal) is not int or ordinal < 0:
        raise ValueError('Invalid organizer relationship input')
    if (context['publisher']['kind'] != 'institution' or context['definition']['role'] != 'institution'
            or context.get('inspection') is None):
        return None
    inspected_links = context['inspection']['links']
    if ordinal >= len(inspected_links) or inspected_links[ordinal] != link:
        raise ValueError('Organizer link does not match its inspected location')
    employer = resolve_employer(db, context['publisher'], context['record'], workspace.get('notice_id'))
    if employer is None or employer['id'] != workspace.get('institution_id'):
        return None
    reference = None
    label = link['title']
    if workspace['identity_state'] != 'confirmed' or edition_relationship(link, workspace['notice_id'])[0] != 'owned':
        from .ingestion_organizer_gazette import declared_gazette_link, resolve_gazette_edition
        declared = declared_gazette_link(link)
        reference = resolve_gazette_edition(db, employer, link) if declared is not None else None
        if reference is None:
            return None
        label = declared['declaration']
        row = db.execute('SELECT payload FROM contest_workspaces WHERE id=?',
                         (canonical_workspace(db, reference['workspace_id']),)).fetchone()
        workspace = json.loads(row['payload'])
    authority = link_authority(link['url'], context['record']['url'], label,
        {'institution': workspace['institution']}, configured_publisher_roots(context['definition']), [])
    if authority is None or authority['role'] != 'organizer':
        return None
    key = identity({'workspace': workspace['id'], 'source': context['source_id'], 'record': context['record_key'], 'url': link['url']})
    # Rebuild the root from this institution's record. The canonical workspace may
    # currently use organizer evidence; copying that proof would create a cycle.
    payload = {'registry_id': context['registry_id'], 'reader_revision': context['reader_revision'], 'employer': employer['evidence'],
        'inspection': {'sha256': context['inspection']['sha256'], 'url': context['inspection']['url'], 'ordinal': ordinal, 'link': link},
        **({'gazette_reference': reference} if reference is not None else {})}
    db.execute('''INSERT INTO ingestion_organizer_links VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id)
        DO UPDATE SET record_revision=excluded.record_revision,payload=excluded.payload''',
        (key, workspace['id'], link['url'], workspace['notice_id'], context['source_id'], context['record_key'], context['record_revision'], encode(payload)))
    return key


def organizer_employer(db, publisher, record, notice=None):
    """Resolve an organizer record only through an exact, currently evidenced concurso link."""
    from .ingestion_employers import issuer_name
    if not isinstance(publisher, dict) or not isinstance(record, dict):
        raise ValueError('Invalid organizer record input')
    definition = qualified_definition(publisher)
    if publisher['kind'] != 'organizer' or definition['role'] != 'organizer' or not permitted_listing(definition, record['url']):
        return None
    if notice is None:
        notice = record.get('contest_metadata', {}).get('notice_id')
        if notice is None:
            notice = notice_identifier({'pages': [{'page': 1, 'text': record['title'] + '\n' + record.get('excerpt', '')}]})
    notice = canonical_notice_id(notice)
    if notice is None:
        return None
    rows = db.execute('SELECT * FROM ingestion_organizer_links WHERE url=? AND notice_id=? ORDER BY id LIMIT 33', (record['url'], notice)).fetchall()
    if len(rows) > 32:
        return None
    candidates = {}
    for row in rows:
        employer = _current_link(db, row)
        if employer is None:
            continue
        declared = record.get('institution')
        if declared is not None and (not isinstance(declared, str) or not declared.strip() or len(declared) > 1000
                                     or issuer_name(declared) != issuer_name(employer['name'])):
            continue
        if employer['id'] in candidates and candidates[employer['id']]['scope'] != employer['scope']:
            return None
        candidates[employer['id']] = employer
    return next(iter(candidates.values())) if len(candidates) == 1 else None


def organizer_inspection_allowed(db, publisher, record):
    """Permit bounded identity inspection of an exact institution-linked page before its heading is known."""
    from .ingestion_employers import issuer_name
    if not isinstance(publisher, dict) or not isinstance(record, dict):
        raise ValueError('Invalid organizer inspection input')
    definition = qualified_definition(publisher)
    if publisher['kind'] != 'organizer' or definition['role'] != 'organizer' or not permitted_listing(definition, record['url']):
        return False
    rows = db.execute('SELECT * FROM ingestion_organizer_links WHERE url=? ORDER BY id LIMIT 33', (record['url'],)).fetchall()
    if len(rows) > 32:
        return False
    declared = record.get('institution')
    if declared is not None and (not isinstance(declared, str) or not declared.strip() or len(declared) > 1000):
        return False
    for row in rows:
        employer = _current_link(db, row)
        if employer is not None and (declared is None or issuer_name(declared) == issuer_name(employer['name'])):
            return True
    return False


def _current_link(db, row):
    from .ingestion_employers import employer_evidence_current
    if row is None:
        return None
    proof = json.loads(row['payload'])
    publisher = db.execute('SELECT payload FROM registry_sources WHERE id=?', (proof['registry_id'],)).fetchone()
    record = db.execute('SELECT revision,payload FROM discovery_records WHERE source_id=? AND record_key=?',
        (row['source_id'], row['record_key'])).fetchone()
    inspection = db.execute('''SELECT state,payload FROM ingestion_inspection_evidence WHERE source_id=?
        AND record_key=? AND record_revision=?''', (row['source_id'], row['record_key'], row['record_revision'])).fetchone()
    if publisher is None or record is None or record['revision'] != row['record_revision'] or inspection is None or inspection['state'] != 'verified':
        return None
    publisher, inspected = json.loads(publisher['payload']), json.loads(inspection['payload'])
    stored = proof['inspection']
    if (publisher['kind'] != 'institution' or inspected['sha256'] != stored['sha256'] or inspected['url'] != stored['url']
            or stored['ordinal'] >= len(inspected['links']) or inspected['links'][stored['ordinal']] != stored['link']):
        return None
    context = {'registry_id': proof['registry_id'], 'source_id': row['source_id'], 'record_key': row['record_key'],
        'record_revision': row['record_revision'], 'reader_revision': proof['reader_revision'],
        'record': json.loads(record['payload']), 'definition': qualified_definition(publisher), 'inspection': inspected}
    try:
        require_record_context(db, context)
        valid = employer_evidence_current(db, {'institution_id': proof['employer']['organization_id'],
                                             'identity_evidence': {'employer': proof['employer']}})
    except RouteChanged:
        return None
    if not valid:
        return None
    if 'gazette_reference' in proof:
        from .ingestion_organizer_gazette import declared_gazette_link, gazette_edition_current
        reference = proof['gazette_reference']
        declared = declared_gazette_link(stored['link'])
        current = gazette_edition_current(db, reference, proof['employer']['organization_id'])
        if (declared is None or declared['url'] != reference['url'] or current is None
                or current['notice_id'] != reference['notice_id'] or current['digest'] != reference['digest']):
            return None
    workspace = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (canonical_workspace(db, row['workspace_id']),)).fetchone()
    if workspace is None:
        return None
    workspace = json.loads(workspace['payload'])
    if workspace.get('institution_id') != proof['employer']['organization_id'] or workspace.get('notice_id') != row['notice_id']:
        return None
    employer = proof['employer']
    return {'id': employer['organization_id'], 'name': employer['name'], 'scope': employer['scope'], 'registry_id': employer['registry_id'],
        'evidence': {**employer, 'organizer_link': {'id': row['id'], 'fingerprint': identity(proof)}}}


def organizer_evidence_current(db, proof):
    """Fence stored organizer-based identity or file grants against their original institution edge."""
    if not isinstance(proof, dict) or not isinstance(proof.get('id'), str) or not isinstance(proof.get('fingerprint'), str):
        raise ValueError('Invalid retained organizer relationship')
    row = db.execute('SELECT * FROM ingestion_organizer_links WHERE id=?', (proof['id'],)).fetchone()
    return row is not None and identity(json.loads(row['payload'])) == proof['fingerprint'] and _current_link(db, row) is not None


def require_organizer_record(db, context):
    """Reject organizer content whose exact institutional relationship is no longer current."""
    if not isinstance(context, dict) or not isinstance(context.get('publisher'), dict) or not isinstance(context.get('record'), dict):
        raise ValueError('Invalid organizer content context')
    if context['publisher']['kind'] == 'organizer' and not organizer_inspection_allowed(db, context['publisher'], context['record']):
        raise RouteChanged('Organizer relationship changed before content access')
