"""Inventory literal files from an identity-verified official concurso content area."""
import json
import re
import time
from urllib.parse import urlsplit

from collectors.authority import source_host
from collectors.banks import normalized, public_url
from .ingestion_inventory import TERMINAL, _document_priority, _retain_grant, _retain_inventory_item, _schedule_owned_work
from .ingestion_record_context import record_context, require_record_context
from .ingestion_resources import register_resource
from .ingestion_routes import RouteChanged, guard_routes
from .ingestion_storage import canonical_workspace, encode, identity, locked_row, transaction
from .ingestion_container_reuse import container_signature, next_unseen_ordinal, prepare_link_reuse, qualified_scan_id
from .job_queue import Acknowledged, JobQueue, verify_lease
from .notice_details import canonical_notice_id


def request_container_inventory(db, repo, context, workspace, fence):
    """Schedule one inspected-content scan or the exact bounded page inspection needed first."""
    record = context['record']
    if (workspace.get('catalog_decision', {}).get('inclusion') == 'excluded'
            and workspace['catalog_decision'].get('stage') not in TERMINAL
            or workspace['kind'] != 'edition' or context['publisher']['kind'] not in ('institution', 'organizer')
            or context['definition']['role'] != context['publisher']['kind'] or record.get('unit_locator') is not None
            or record['url'] == record.get('listing_evidence', {}).get('url')
               and context['definition']['config'].get('record_reader', {}).get('self_link') is not True
               and context['definition']['config'].get('record_reader', {}).get('mode') != 'institution_sections'
            or urlsplit(record['url']).path.casefold().endswith('.pdf')):
        return
    if context['publisher']['kind'] == 'organizer' and 'organizer_link' not in workspace['identity_evidence'].get('employer', {}):
        return
    payload = {'source_id': context['source_id'], 'record_key': context['record_key'],
        'record_revision': context['record_revision'], '_ingestion_fence': fence}
    inspected = context.get('inspection')
    if inspected is None:
        selector = context['definition']['config'].get('document', {})
        if not any(key in selector for key in ('html_tag', 'html_class')):
            return
        key = 'container_inspection:' + identity({'source': context['source_id'], 'record': context['record_key']})
        # A finished attempt for this revision must not loop admission back into inspection forever.
        previous = db.execute('SELECT payload FROM worker_jobs WHERE job_key=?', (key,)).fetchone()
        if previous is None or json.loads(previous['payload'])['record_revision'] != context['record_revision']:
            JobQueue(repo).enqueue('ingestion_inspection', key, {**payload, 'inspection_purpose': 'container'}, transaction=db)
        return
    from .ingestion_encoding_context import current_inspection, request_inspection_requalification
    if not current_inspection(inspected):
        request_inspection_requalification(db, repo, context, fence)
        return
    if 'links' not in inspected:
        return
    signature = container_signature(context, workspace)
    scan = identity({'source': context['source_id'], 'record': context['record_key'],
        'revision': context['record_revision'], 'digest': inspected['sha256'], 'context': signature})
    scan = qualified_scan_id(db, scan)
    db.execute("INSERT INTO ingestion_container_scans VALUES (?,?,?,?,?,?,0,'ready',?) ON CONFLICT DO NOTHING",
        (scan, workspace['id'], context['source_id'], context['record_key'], context['record_revision'],
         inspected['sha256'], int(time.time())))
    db.execute('''INSERT INTO ingestion_container_contexts(scan_id,fingerprint,generation)
        SELECT ?,?,COALESCE(MAX(generation),0)+1 FROM ingestion_container_contexts WHERE fingerprint=?
        ON CONFLICT DO NOTHING''', (scan, signature, signature))
    from .ingestion_linked_act_preview import wake_changed_linked_acts
    wake_changed_linked_acts(db, repo, context, workspace, scan, fence)
    state = db.execute('SELECT state FROM ingestion_container_scans WHERE id=?', (scan,)).fetchone()['state']
    if state == 'ready':
        JobQueue(repo).enqueue('ingestion_container', 'container_inventory:' + scan,
                              {**payload, 'scan_id': scan}, transaction=db)


def scan_container(repo, job):
    """Retain at most sixteen literal relationships with an atomic checkpoint for each link."""
    context = record_context(repo, job)
    inspected = context.get('inspection')
    from .ingestion_encoding_context import current_inspection
    if not current_inspection(inspected) or 'links' not in inspected:
        raise RouteChanged('Container content requires current verified inspection')
    upgraded = _handoff_unqualified_scan(repo, job, context)
    if upgraded is not None:
        return upgraded
    for _ in range(16):
        with transaction(repo) as db:
            row, payload = _scan_state(db, repo, job, context)
            if row is None:
                return Acknowledged('container_requalified')
            fingerprint = container_signature(context, payload)
            prepare_link_reuse(db, context, payload, row, fingerprint)
            cursor = next_unseen_ordinal(db, row['id'], row['cursor'], len(inspected['links']))
            if cursor == len(inspected['links']):
                db.execute('UPDATE ingestion_container_scans SET cursor=? WHERE id=?', (cursor, row['id']))
                break
            # Commit one resource before locking another, avoiding opposite-order shared-resource locks.
            _retain_link(db, repo, context, payload, row['id'], cursor, inspected['links'][cursor], job['payload']['_ingestion_fence'])
            cursor = next_unseen_ordinal(db, row['id'], cursor + 1, len(inspected['links']))
            db.execute('UPDATE ingestion_container_scans SET cursor=?,updated_at=? WHERE id=?',
                       (cursor, int(time.time()), row['id']))
            verify_lease(db, job)
    with transaction(repo) as db:
        row, _ = _scan_state(db, repo, job, context)
        if row is None:
            return Acknowledged('container_requalified')
        cursor = row['cursor']
        complete = cursor == len(inspected['links'])
        db.execute('UPDATE ingestion_container_scans SET cursor=?,state=?,updated_at=? WHERE id=?',
            (cursor, 'complete' if complete else 'ready', int(time.time()), row['id']))
        verify_lease(db, job)
        db.execute('''UPDATE worker_jobs SET state=?,attempts=0,available_at=?,updated_at=?,
            lease_token=NULL,lease_until=NULL WHERE id=?''',
            ('succeeded' if complete else 'queued', int(time.time()), int(time.time()), job['id']))
    return Acknowledged('container_complete' if complete else 'container_continued')


def _handoff_unqualified_scan(repo, job, context):
    with repo.connection() as db:
        marker = db.execute('SELECT 1 FROM ingestion_container_contexts WHERE scan_id=?', (job['payload']['scan_id'],)).fetchone()
    if marker is not None:
        return None
    with transaction(repo) as db:
        row, workspace = _scan_state(db, repo, job, context, allow_unqualified=True)
        _redirect_scan(db, repo, job, context, workspace)
    return Acknowledged('container_requalified')


def _redirect_scan(db, repo, job, context, workspace):
    verify_lease(db, job)
    request_container_inventory(db, repo, context, workspace, job['payload']['_ingestion_fence'])
    db.execute('''UPDATE worker_jobs SET state='succeeded',lease_token=NULL,lease_until=NULL,updated_at=?
        WHERE id=?''', (int(time.time()), job['id']))


def _scan_state(db, repo, job, context, allow_unqualified=False):
    guard_routes(db, job['kind'], job['payload'])
    require_record_context(db, context)
    from .ingestion_storage import try_lock_admission_pool
    try_lock_admission_pool(db)
    row = db.execute('SELECT * FROM ingestion_container_scans WHERE id=?', (job['payload']['scan_id'],)).fetchone()
    if (row is None or row['source_id'] != context['source_id'] or row['record_key'] != context['record_key']
            or row['record_revision'] != context['record_revision'] or row['digest'] != context['inspection']['sha256']):
        raise RouteChanged('Container scan no longer matches inspected evidence')
    workspace = canonical_workspace(db, row['workspace_id'])
    if workspace != row['workspace_id']:
        raise RouteChanged('Container workspace identity changed')
    payload = json.loads(locked_row(db, 'contest_workspaces', 'id', workspace)['payload'])
    if allow_unqualified:
        return row, payload
    marker = db.execute('SELECT fingerprint,prepared FROM ingestion_container_contexts WHERE scan_id=?', (row['id'],)).fetchone()
    signature = container_signature(context, payload)
    if marker is None or marker['fingerprint'] != signature:
        # Keep the old scan's identity and decisions intact; the child is qualified for today's scope.
        _redirect_scan(db, repo, job, context, payload)
        return None, payload
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    row = db.execute('SELECT * FROM ingestion_container_scans WHERE id=?' + suffix, (row['id'],)).fetchone()
    return row, payload


def _retain_link(db, repo, context, workspace, scan, ordinal, link, fence):
    from .ingestion_organizers import retain_organizer_link
    state, reason = link_relationship(link, workspace.get('notice_id'))
    closed = workspace['status'] in TERMINAL or workspace.get('catalog_decision', {}).get('inclusion') == 'excluded'
    if state == 'owned' and closed and _document_priority(link['title'])[0] not in ('schedule', 'lifecycle'):
        state, reason = 'ignored', 'contest_no_longer_current'
    db.execute('''INSERT INTO ingestion_container_links VALUES (?,?,?,?,?,?,?) ON CONFLICT DO NOTHING''',
        (scan, ordinal, workspace['id'], link['url'], state, reason, encode(link)))
    if state != 'owned':
        if state == 'unresolved' and 'homolog' in normalized(link['title']):
            from .ingestion_linked_act_preview import request_linked_act_preview
            request_linked_act_preview(db, repo, context, workspace, scan, ordinal, link, fence)
        from .ingestion_link_sections import revoke_unqualified_inspected_grants
        revoke_unqualified_inspected_grants(db, context, workspace, link['url'])
        if state == 'ignored' and reason == 'not_a_literal_pdf':
            link_id = retain_organizer_link(db, context, workspace, link, ordinal)
            if link_id is not None:
                from .ingestion_organizer_acquisition import request_organizer_acquisition
                request_organizer_acquisition(db, repo, link_id)
        return
    resource = register_resource(repo, context['source_id'], link['url'], connection=db)
    evidence = {'inspection': {'sha256': context['inspection']['sha256'], 'url': context['inspection']['url'],
        'ordinal': ordinal, 'link': link, 'encoding_evidence': context['inspection']['encoding_evidence']}}
    evidence['inspection']['publications'] = attachment_publications(context, workspace, link['url'])
    grant = _retain_grant(db, context, workspace, resource, 'whole', 'container', evidence, link['url'])
    record = {**context['record'], 'title': link['title'] or 'Documento oficial',
        'published_at': link.get('published_at'), 'field_evidence': {'published_at': {
            **evidence['inspection'], 'publication': link.get('publication_evidence')}}}
    _retain_inventory_item(db, workspace, record, resource, 'whole', link['url'], grant)
    _schedule_owned_work(db, repo, context, workspace, resource, 'whole', grant, evidence, 'container', link['url'])


def attachment_publications(context, workspace, url):
    """Retain every current same-file literal date proof, including contradictory links."""
    return [{'published_at': sibling.get('published_at'), 'field_evidence': {
        'url': context['inspection']['url'], 'sha256': context['inspection']['sha256'],
        'link': sibling, 'publication': sibling.get('publication_evidence')}}
        for sibling in context['inspection']['links']
        if sibling['url'] == url and link_relationship(sibling, workspace.get('notice_id'))[0] == 'owned']


def link_relationship(link, notice):
    """Require a literal PDF and one matching container edition; retain uncertainty without crawling it."""
    if (not isinstance(link, dict) or not isinstance(link.get('url'), str) or not isinstance(link.get('literal'), str)
            or not isinstance(link.get('title'), str) or not isinstance(link.get('headings'), list)
            or any(not isinstance(value, str) for value in link['headings'])):
        raise ValueError('Invalid inspected container link')
    from .ingestion_attachment_dates import validate_publication_metadata
    validate_publication_metadata(link)
    if not public_url(link['url']) or source_host(link['url']) is None:
        return 'ignored', 'non_public_link'
    parsed = urlsplit(link['url'])
    if not parsed.path.casefold().endswith('.pdf') and link.get('type') != 'application/pdf':
        return 'ignored', 'not_a_literal_pdf'
    return edition_relationship(link, notice)


def edition_relationship(link, notice):
    """Require one explicit matching edition in the link's content headings and label."""
    if (not isinstance(link, dict) or not isinstance(link.get('headings'), list) or not isinstance(link.get('title'), str)
            or any(not isinstance(value, str) for value in link['headings'])):
        raise ValueError('Invalid edition link context')
    text = normalized('\n'.join([*link['headings'], link['title']]))
    notices = {canonical_notice_id('/'.join(match)) for match in re.findall(
        r'\bedital\s*(?:n[.oº° ]*)?(\d+)\s*/\s*((?:19|20)\d{2})\b', text)}
    if notice is None or notices != {canonical_notice_id(notice)}:
        return 'unresolved', 'edition_relationship_unconfirmed'
    if re.search(r'\b(?:outros concursos|concursos anteriores|arquivo de concursos)\b', text):
        return 'unresolved', 'other_contests_section'
    from .ingestion_link_sections import whole_gazette_reference
    if whole_gazette_reference(link):
        return 'unresolved', 'gazette_unit_relationship_unconfirmed'
    explicit = re.search(r'\bedital\s*(?:n[.oº° ]*)?\d+\s*/\s*(?:19|20)\d{2}\b', normalized(link['title']))
    from .ingestion_link_sections import document_section_relationship
    if explicit is None and not document_section_relationship(link):
        return 'unresolved', 'document_section_relationship_unconfirmed'
    return 'owned', 'verified_container_literal_pdf'


def unresolved_container_links(repo, workspace_id):
    """Expose only current unresolved relationships after the caller has checked account workspace access."""
    from .ingestion_storage import identifier
    identifier(workspace_id)
    query = ''' FROM ingestion_container_scans scan JOIN ingestion_container_links link ON link.scan_id=scan.id
        JOIN discovery_records record ON record.source_id=scan.source_id AND record.record_key=scan.record_key
        AND record.revision=scan.record_revision
        JOIN ingestion_inspection_evidence evidence ON evidence.source_id=scan.source_id
        AND evidence.record_key=scan.record_key AND evidence.record_revision=scan.record_revision
        AND evidence.state='verified' WHERE scan.workspace_id=? AND link.state='unresolved'
        AND '''
    with repo.connection() as db:
        query += repo._json_field(db, 'evidence.payload', 'sha256') + '=scan.digest'
        total = db.execute('SELECT COUNT(*)' + query, (workspace_id,)).fetchone()[0]
        rows = db.execute('SELECT link.url,link.reason,link.payload' + query + ' ORDER BY scan.id,link.ordinal LIMIT 100', (workspace_id,)).fetchall()
    return {'total': total, 'items': [{'url': row['url'], 'title': json.loads(row['payload'])['title'],
        'reason': row['reason']} for row in rows]}
