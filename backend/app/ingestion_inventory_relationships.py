"""Resolve institution publisher relationships from existing current evidence."""
import base64
import binascii
import json

from .ingestion_authority import _authority_chain
from .ingestion_registry import reader_status
from .ingestion_routes import RouteChanged
from .ingestion_storage import identifier

LIMIT = 10


def publisher_relationships(repo, institution_id, gazette_cursor=None, organizer_cursor=None):
    """Return bounded current gazette and contest-specific organizer evidence."""
    identifier(institution_id)
    gazette_after = _position(gazette_cursor, institution_id, 'gazette')
    organizer_after = _position(organizer_cursor, institution_id, 'organizer')
    with repo.connection() as db:
        employer = db.execute('SELECT organization_id FROM ingestion_employer_names WHERE registry_id=? AND active=1',
                              (institution_id,)).fetchone()
        if employer is None or not _authority_chain(db, institution_id):
            return {'gazette': _role([], False), 'organizer': _role([], False)}
        organization_id = employer['organization_id']
        gazettes = _gazette_candidates(repo, db, institution_id, gazette_after)
        organizers = _organizer_candidates(db, institution_id, organizer_after)
    gazette_items = []
    for row in gazettes[:LIMIT]:
        item = _gazette_evidence(repo, row, institution_id, organization_id)
        if item is not None:
            gazette_items.append(item)
    organizer_items = []
    for row in organizers[:LIMIT]:
        item = _organizer_evidence(repo, row, institution_id, organization_id)
        if item is not None:
            organizer_items.append(item)
    gazette_next = _cursor(institution_id, 'gazette', [gazettes[LIMIT - 1]['workspace_id'],
        gazettes[LIMIT - 1]['source_id'], gazettes[LIMIT - 1]['record_key'], gazettes[LIMIT - 1]['revision']]) if len(gazettes) > LIMIT else None
    organizer_next = _cursor(institution_id, 'organizer', organizers[LIMIT - 1]['id']) if len(organizers) > LIMIT else None
    return {'gazette': _role(gazette_items, bool(gazette_next), gazette_next),
            'organizer': _role(organizer_items, bool(organizer_next), organizer_next)}


def _gazette_candidates(repo, db, institution, after):
    role = repo._json_field(db, 'channel.payload', 'role')
    return db.execute('''SELECT link.source_id,link.record_key,link.revision,workspace.id AS workspace_id
        FROM ingestion_employer_dependencies dependency JOIN contest_workspaces workspace ON workspace.id=dependency.workspace_id
        JOIN workspace_record_links link ON link.workspace_id=workspace.id
        JOIN ingestion_channel_aliases alias ON alias.source_id=link.source_id
        JOIN ingestion_channels channel ON channel.id=alias.channel_id
        WHERE dependency.registry_id=? AND workspace.canonical_id IS NULL AND ''' + role + "='gazette' " +
        'AND (workspace.id,link.source_id,link.record_key,link.revision)>(?,?,?,?) '
        'ORDER BY workspace.id,link.source_id,link.record_key,link.revision LIMIT ?', (institution, *after, LIMIT + 1)).fetchall()


def _gazette_evidence(repo, row, institution, organization):
    from .ingestion_employers import employer_evidence_current, resolve_employer
    from .ingestion_record_context import evidence_context, require_record_context
    from .ingestion_inventory_ledger import _display_url
    try:
        context = evidence_context(repo, row['source_id'], row['record_key'], row['revision'])
        if context['publisher']['kind'] != 'gazette':
            return None
        with repo.connection() as db:
            found = db.execute('SELECT payload FROM contest_workspaces WHERE id=? AND canonical_id IS NULL',
                               (row['workspace_id'],)).fetchone()
            if found is None:
                return None
            workspace = json.loads(found['payload'])
            require_record_context(db, context)
            proof = workspace.get('identity_evidence', {}).get('employer', {})
            if (workspace.get('institution_id') != organization or proof.get('registry_id') != institution
                    or not employer_evidence_current(db, workspace)):
                return None
            employer = resolve_employer(db, context['publisher'], context['record'], workspace.get('notice_id'))
            if employer is None or employer['id'] != organization:
                return None
            locator = context['record'].get('unit_locator')
            if isinstance(locator, dict):
                version = db.execute('SELECT digest,archive_key FROM resource_versions WHERE resource_key=? AND revision=?',
                    (locator['resource_key'], locator['raw_revision'])).fetchone()
                evidence = {'sha256': version['digest'], 'archive_key': version['archive_key']} if version else {}
            else:
                evidence = context['record'].get('listing_evidence', {})
            if not evidence.get('sha256') or not evidence.get('archive_key'):
                return None
        return {'sha256': evidence.get('sha256'), 'archive_key': evidence.get('archive_key'), 'publisher_id': context['registry_id'], 'source_url': _display_url(context['record']['url']),
                'workspace_id': row['workspace_id'], 'notice_id': workspace.get('notice_id'),
                'record_key': row['record_key'], 'record_revision': row['revision']}
    except (RouteChanged, ValueError):
        return None


def _organizer_candidates(db, institution, after):
    reader = reader_status(db, institution)
    if reader['channel_id'] is None:
        return []
    return db.execute('''SELECT link.* FROM ingestion_organizer_links link JOIN ingestion_channel_aliases alias
        ON alias.source_id=link.source_id WHERE alias.channel_id=? AND link.id>? ORDER BY link.id LIMIT ?''',
        (reader['channel_id'], after, LIMIT + 1)).fetchall()


def _organizer_evidence(repo, row, institution, organization):
    from .ingestion_organizers import _current_link
    from .ingestion_inventory_ledger import _display_url
    try:
        with repo.connection() as db:
            current = db.execute('SELECT * FROM ingestion_organizer_links WHERE id=?', (row['id'],)).fetchone()
            link = _current_link(db, current) if current is not None else None
            if current is not None:
                row = current
            receipt = db.execute("""SELECT payload FROM ingestion_inspection_evidence WHERE source_id=?
                AND record_key=? AND record_revision=? AND state='verified'""",
                (row['source_id'], row['record_key'], row['record_revision'])).fetchone()
            evidence = json.loads(receipt['payload']) if receipt is not None else {}
        if (link is None or link['registry_id'] != institution or link['id'] != organization
                or not evidence.get('sha256') or not evidence.get('archive_key')):
            return None
        return {'relationship_id': row['id'], 'source_url': _display_url(row['url']), 'sha256': evidence.get('sha256'),
                'archive_key': evidence.get('archive_key'), 'workspace_id': row['workspace_id'],
                'notice_id': row['notice_id'], 'record_key': row['record_key'], 'record_revision': row['record_revision']}
    except (RouteChanged, ValueError):
        return None


def _role(items, truncated, next_cursor=None):
    return {'state': 'evidenced' if items else 'unknown', 'items': items, 'truncated': truncated,
            'next_cursor': next_cursor,
            'basis': 'Current contest evidence; missing proof does not prove absence. Restart from the first page to include newly inserted earlier records.'}


def _cursor(institution, role, position):
    value = json.dumps({'institution': institution, 'role': role, 'position': position}, separators=(',', ':')).encode()
    return base64.urlsafe_b64encode(value).decode().rstrip('=')


def _position(cursor, institution, role):
    if cursor is None:
        return ['', '', '', 0] if role == 'gazette' else ''
    if not isinstance(cursor, str) or not 1 <= len(cursor) <= 4096:
        raise ValueError('Invalid relationship cursor')
    try:
        value = json.loads(base64.b64decode(cursor + '=' * (-len(cursor) % 4), altchars=b'-_', validate=True))
    except (ValueError, UnicodeDecodeError, binascii.Error):
        raise ValueError('Invalid relationship cursor') from None
    if (not isinstance(value, dict) or set(value) != {'institution', 'role', 'position'}
            or value['institution'] != institution or value['role'] != role):
        raise ValueError('Invalid relationship cursor')
    position = value['position']
    if role == 'gazette' and (not isinstance(position, list) or len(position) != 4
            or any(not isinstance(item, str) or not item or len(item) > 240 for item in position[:3])
            or type(position[3]) is not int or position[3] < 1):
        raise ValueError('Invalid relationship cursor')
    if role == 'organizer' and (not isinstance(position, str) or not position or len(position) > 240):
        raise ValueError('Invalid relationship cursor')
    return position
