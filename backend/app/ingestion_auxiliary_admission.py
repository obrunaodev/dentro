"""Bind an exact captured event to its already confirmed institutional edition."""
import re

from collectors.banks import normalized
from .ingestion_organizers import _current_link
from .ingestion_routes import RouteChanged
from .ingestion_storage import canonical_workspace
from .notice_details import canonical_notice_id


def auxiliary_admission(db, context):
    """Resolve only the current institution-approved edge, never a host-wide event."""
    publisher = context['publisher']
    proof = publisher.get('authority_evidence', {})
    descriptor = context['definition']['config']['record_reader']['descriptor']
    if (publisher['kind'] != 'organizer' or proof.get('method') != 'archived_institution_concurso_link'
            or descriptor['parent']['organizer_link_id'] != proof.get('organizer_link_id')
            or context['record']['url'] != publisher['url']):
        raise RouteChanged('Auxiliary event has no exact institutional edition edge')
    row = db.execute('SELECT * FROM ingestion_organizer_links WHERE id=?', (proof['organizer_link_id'],)).fetchone()
    if row is None or row['url'] != context['record']['url'] or _current_link(db, row) is None:
        raise RouteChanged('Auxiliary event institutional edition edge changed')
    notice = canonical_notice_id(row['notice_id'])
    if notice is None:
        raise RouteChanged('Institutional edition edge has no confirmed notice')
    title = normalized(context['record']['title'])
    stated = {canonical_notice_id('/'.join(parts)) for parts in re.findall(
        r'\bedital\s*(?:n[.oº° ]*)?(\d+)\s*/\s*((?:19|20)\d{2})\b', title)}
    if stated and stated != {notice}:
        raise RouteChanged('Auxiliary event title contradicts the institutional edition')
    return {'action': 'admit', 'kind': 'edition', 'notice_id': notice,
        'parent_workspace_id': canonical_workspace(db, row['workspace_id']),
        'original_published_at': None, 'original_publication_evidence': None, 'authorization_reference': None}
