"""Bind a declared organizer link to a separately verified gazette edition."""
import json
import re

from collectors.archive import read_public_archive
from collectors.banks import normalized
from .ingestion_html import current_html_projection
from .ingestion_routes import RouteChanged
from .ingestion_storage import canonical_workspace
from .notice_details import canonical_notice_id, notice_identifier


def declared_gazette_link(link):
    """Require one same-paragraph gazette and one explicitly declared organizer link."""
    paragraph = link.get('paragraph_context')
    if not isinstance(paragraph, dict) or set(paragraph) != {'text', 'urls', 'locator'}:
        return None
    text, urls = paragraph['text'], paragraph['urls']
    if (not isinstance(text, str) or len(text) > 4000 or not isinstance(urls, list) or len(urls) != 2
            or urls[1] != link['url'] or urls[0] == urls[1] or not isinstance(link['title'], str)
            or not link['title'] or text.count(link['title']) != 1):
        return None
    prefix = text.split(link['title'], 1)[0]
    declaration = re.split(r'[.!?]\s+', prefix)[-1]
    full = normalized(text)
    if (not re.search(r'\bedital\b.*\bconcurso\b.*\bdiario oficial\b', full)
            or not re.search(r'\b(?:banca|organizadora|executora)\b', normalized(declaration))
            or re.search(r'\b(?:outros concursos|concursos anteriores|outro certame)\b', full)):
        return None
    return {'url': urls[0], 'declaration': declaration[-300:] + link['title']}


def resolve_gazette_edition(db, employer, link):
    """Find one current official gazette grant for the exact paragraph article URL."""
    declared = declared_gazette_link(link)
    if declared is None:
        return None
    rows = db.execute('''SELECT grant_row.* FROM ingestion_resource_grants grant_row
        JOIN linked_resources resource ON resource.resource_key=grant_row.resource_key
        WHERE resource.url=? AND grant_row.active=1 AND grant_row.method='container'
        ORDER BY grant_row.id LIMIT 33''', (declared['url'],)).fetchall()
    if len(rows) > 32:
        return None
    matches = []
    for row in rows:
        proof = {'grant_id': row['id'], 'url': declared['url'], 'workspace_id': row['workspace_id']}
        current = gazette_edition_current(db, proof, employer['id'])
        if current is not None:
            matches.append({**proof, **current})
    return matches[0] if len(matches) == 1 else None


def gazette_edition_current(db, proof, organization):
    """Recheck current gazette authority, archived article, issuer and edition workspace."""
    from .ingestion_permissions import _current_grant
    row = db.execute('SELECT * FROM ingestion_resource_grants WHERE id=? AND active=1', (proof['grant_id'],)).fetchone()
    if row is None or row['method'] != 'container' or row['workspace_id'] != proof['workspace_id']:
        return None
    grant = json.loads(row['payload'])
    if grant.get('url') != proof['url'] or grant.get('evidence', {}).get('gazette_publication') is not True:
        return None
    try:
        if not _current_grant(db, row, {'ownership': 'container'}):
            return None
        workspace_id = canonical_workspace(db, row['workspace_id'])
        found = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (workspace_id,)).fetchone()
        if found is None:
            return None
        workspace = json.loads(found['payload'])
        if workspace.get('identity_state') != 'confirmed' or workspace.get('institution_id') != organization:
            return None
        source = db.execute('SELECT payload FROM registry_sources WHERE id=?', (grant['registry_id'],)).fetchone()
        if source is None or json.loads(source['payload']).get('kind') != 'gazette':
            return None
        stored = db.execute('''SELECT v.digest,v.archive_key,s.payload FROM ingestion_resource_state r
            JOIN resource_semantics s ON s.resource_key=r.resource_key AND s.generation=r.semantic_generation
            JOIN resource_versions v ON v.resource_key=s.resource_key AND v.revision=s.raw_revision
            WHERE r.resource_key=?''', (row['resource_key'],)).fetchone()
        if stored is None:
            return None
        projection = json.loads(stored['payload'])
        if not current_html_projection(projection):
            return None
        read_public_archive(stored['archive_key'], stored['digest'], 10 * 1024 * 1024)
        head = projection['text'][:5000]
        notice = canonical_notice_id(notice_identifier({'pages': [{'page': 1, 'text': head}]}))
        if (notice is None or notice != workspace.get('notice_id')
                or normalized(workspace['institution']) not in normalized(head)):
            return None
        return {'notice_id': notice, 'digest': stored['digest']}
    except (RouteChanged, ValueError, OSError, KeyError, TypeError):
        return None


def inspection_gazette_reference(db, context, links):
    """Resolve one institutional page to one verified gazette-backed edition."""
    from .ingestion_employers import resolve_employer
    if context['publisher']['kind'] != 'institution' or not isinstance(links, list):
        return None
    employer = resolve_employer(db, context['publisher'], context['record'])
    if employer is None:
        return None
    matches = []
    for ordinal, link in enumerate(links):
        if declared_gazette_link(link) is not None:
            reference = resolve_gazette_edition(db, employer, link)
            if reference is not None:
                matches.append({**reference, 'organizer_ordinal': ordinal})
    return matches[0] if len(matches) == 1 else None


def inspection_gazette_current(db, context):
    """Fence the retained paragraph and gazette relationship before admission."""
    inspection = context.get('inspection')
    reference = inspection.get('gazette_reference') if isinstance(inspection, dict) else None
    if not isinstance(reference, dict):
        return None
    ordinal = reference.get('organizer_ordinal')
    links = inspection.get('links', [])
    if type(ordinal) is not int or not 0 <= ordinal < len(links):
        return None
    current = inspection_gazette_reference(db, context, links)
    return current if current == reference else None
