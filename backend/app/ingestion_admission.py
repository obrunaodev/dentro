"""Admit specific official records without making navigation or a shared URL an edition."""
import json
import re
import time

from collectors.banks import normalized
from .catalog_window import catalog_window, _opening_date
from .ingestion_employers import resolve_employer, retain_employer_dependencies
from .ingestion_inventory import retain_record_inventory
from .ingestion_record_context import record_context, require_record_context
from .ingestion_routes import RouteChanged, guard_routes
from .ingestion_storage import canonical_workspace, encode, identity, try_lock_admission_pool, lock_workspace_plan, locked_row, transaction, workspace_plan
from .job_queue import Acknowledged, JobQueue, verify_lease
from .notice_details import canonical_notice_id, notice_identifier


def admission_decision(context):
    """Keep acquisition independent of IT vocabulary and require specific concurso evidence."""
    if not isinstance(context, dict) or not isinstance(context.get('record'), dict):
        raise ValueError('Invalid candidate admission context')
    record, definition = context['record'], context['definition']
    proof = context.get('publisher', {}).get('authority_evidence', {})
    portal = proof if proof.get('method') == 'archived_gazette_portal_edition' else None
    if portal is not None and (record.get('record_key') != portal['match']['record_key']
                               or record.get('url') != portal['match']['detail_url']):
        return {'action': 'exclude', 'reason': 'outside_verified_portal_edition'}
    if definition['config'].get('record_reader', {}).get('mode') == 'auxiliary_event':
        return {'action': 'inspect', 'reason': 'auxiliary_opening_identity_unconfirmed'}
    title = normalized(record['title'])
    excerpt = record.get('excerpt')
    if excerpt is None:
        excerpt = ''
    if not isinstance(excerpt, str):
        raise ValueError('Invalid candidate excerpt')
    if '<' in excerpt and '>' in excerpt:
        from collectors.document_html import DocumentHTML
        parser = DocumentHTML()
        parser.feed(excerpt)
        excerpt = ''.join(parser.parts)
    original_text = record['title'] + '\n' + excerpt
    if context.get('inspection') is not None:
        from .ingestion_encoding_context import current_inspection
        if not current_inspection(context['inspection']):
            return {'action': 'inspect', 'reason': 'inspection_decoding_requires_requalification'}
        original_text += '\n' + context['inspection']['text']
    text = normalized(original_text)
    if definition['config'].get('authority_directory'):
        return {'action': 'directory', 'reason': 'institution_directory_record'}
    reference = (context.get('inspection') or {}).get('gazette_reference')
    if isinstance(reference, dict):
        return {'action': 'admit', 'kind': 'edition', 'notice_id': reference['notice_id'],
            'original_published_at': None, 'original_publication_evidence': None, 'authorization_reference': None}
    if record['record_type'] in ('navigation', 'listing') or re.fullmatch(r'(?:concursos?(?: publicos?)?|editais|arquivo)(?: (?:de )?20\d{2})?', title):
        document = definition['config'].get('document', {})
        if (record['record_type'] == 'contest_candidate' and context['publisher']['kind'] == 'institution'
                and any(document.get(key) for key in ('html_tag', 'html_class'))):
            return {'action': 'inspect', 'reason': 'institution_page_needs_edition_evidence'}
        return {'action': 'listing', 'reason': 'listing_navigation_only'}
    if 'unit_locator' in record and not record.get('boundary_evidence', {}).get('confirmed'):
        return {'action': 'inspect', 'reason': 'act_boundary_unconfirmed'}
    if re.match(r'^(?:edital (?:de )?)?(?:processo seletivo (?:de )?)?estagio\b', title):
        return {'action': 'exclude', 'reason': 'internship_selection'}
    if re.match(r'^(?:edital (?:de )?)?processo seletivo\b.*\b(?:professor substituto|professor visitante|contratacao temporaria)\b', title):
        return {'action': 'exclude', 'reason': 'temporary_selection'}
    if re.match(r'^(?:edital (?:de )?)?(?:processo seletivo (?:de )?)?bolsista\b', title):
        return {'action': 'exclude', 'reason': 'scholarship_selection'}
    if re.match(r'^(?:edital (?:de )?)?(?:processo seletivo simplificado|estagio|licitacao|pregao|fomento)\b', title):
        return {'action': 'exclude', 'reason': 'unsupported_selection_kind'}
    # A numbered edital can put the selection type in its own heading, not its title.
    selection_text = ' '.join(text.split())
    temporary_heading = re.search(r'\b(?:edital (?:de )?|torna publico (?:o )?)processo seletivo simplificado para '
                                  r'(?:a )?selecao de (?:professor|docente) substituto\b', selection_text)
    prefix = selection_text[max(0, temporary_heading.start() - 50):temporary_heading.start()] if temporary_heading else ''
    uncertain = re.search(r'\b(?:nao (?:se trata de |e |sera )?|podera (?:ser |haver )?|futuro )$', prefix)
    if temporary_heading and not uncertain and not re.search(r'\bconcurso publico\b', selection_text):
        return {'action': 'exclude', 'reason': 'temporary_selection'}
    if definition['config'].get('record_reader', {}).get('mode') in ('institution_hierarchy', 'institution_sections', 'institution_menu'):
        from .ingestion_lead_admission import lead_decision
        return lead_decision(context)
    if not re.search(r'\bconcursos? publicos?\b', text):
        return {'action': 'inspect', 'reason': 'specific_concurso_evidence_missing'}
    metadata = record.get('contest_metadata', {})
    notice = canonical_notice_id(metadata.get('notice_id'))
    if notice is None:
        notices = {canonical_notice_id('/'.join(match)) for match in re.findall(
            r'\bedital\s*(?:n[.oº° ]*)?(\d+)\s*/\s*((?:19|20)\d{2})\b', text)}
        if len(notices) > 1:
            return {'action': 'inspect', 'reason': 'multiple_edition_references'}
        notice = canonical_notice_id(notice_identifier({'pages': [{'page': 1, 'text': original_text}]}))
    if notice is None and portal is not None:
        from .ingestion_portal_edition import _card_notice
        if _card_notice(record['title']) == portal['match']['notice_id']:
            notice = portal['match']['notice_id']
    operative = re.search(r'\b(?:fica[m]? autorizad[oa]s?|autorizo|autorizar)\b.{0,160}\bconcurso publico\b', text) is not None
    # Only an authorization channel with a numbered order may use an issuer's
    # short affirmative summary in place of operative text.
    summary = normalized(excerpt).strip()
    issuer_summary = (definition['role'] == 'authorization' and _authorization_reference(normalized(record['title'])) is not None
                      and re.fullmatch(r'autoriza a realizacao de concurso publico para provimento de cargos '
                                       r'do quadro de pessoal (?:d[ao] |da |do )[^.;:]{3,200}[.]?', summary) is not None)
    if re.search(r'\b(?:nao autoriza|podera autorizar|depende de aprovacao)\b', text):
        return {'action': 'inspect', 'reason': 'authorization_requires_operative_confirmation'}
    authorization = (operative and (definition['role'] == 'authorization' or record.get('boundary_evidence', {}).get('confirmed') is True)) or issuer_summary
    original = record.get('original_published_at') if not authorization else record.get('published_at')
    original_evidence = None
    if original is None and not authorization and record.get('unit_locator') is not None and record.get('boundary_evidence', {}).get('confirmed') is True:
        dated = _opening_date({'url': record['url'], 'pages': [{'page': record['unit_locator']['start']['page'],
                             'text': record['excerpt']}]})
        if dated is not None:
            original, citation = dated
            original_evidence = {**citation, **{key: record['boundary_evidence'][key] for key in ('archive_key', 'sha256')}}
    if original is not None and original < catalog_window()['from_date']:
        return {'action': 'exclude', 'reason': 'original_publication_before_window'}
    return {'action': 'admit', 'kind': 'authorization' if authorization else 'edition',
            'notice_id': None if authorization else notice, 'original_published_at': original,
            'original_publication_evidence': original_evidence,
            'authorization_reference': _authorization_reference(text) if authorization else None}


def _authorization_reference(text):
    from .ingestion_authorization_reference import authorization_order_reference
    return authorization_order_reference(text)


def admit_record(repo, job):
    """Commit admission and its ledger links; return None when bounded inspection must supply evidence."""
    context = record_context(repo, job)
    decision = admission_decision(context)
    auxiliary = context['definition']['config'].get('record_reader', {}).get('mode') == 'auxiliary_event'
    if decision['action'] == 'inspect' and not auxiliary:
        return None
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        publisher = require_record_context(db, context)
        if (context.get('inspection') or {}).get('gazette_reference') is not None:
            from .ingestion_organizer_gazette import inspection_gazette_current
            if inspection_gazette_current(db, context) is None:
                raise RouteChanged('Institution page gazette relationship changed before admission')
        if auxiliary:
            from .ingestion_auxiliary_admission import auxiliary_admission
            decision = auxiliary_admission(db, context)
        # Organizer evidence locks its parent institution's record. Acquire that
        # evidence before the admission pool, which the parent's admission needs.
        hierarchy = context['definition']['config'].get('record_reader', {}).get('mode') in ('institution_hierarchy', 'institution_sections', 'institution_menu')
        if hierarchy and decision.get('reason') == 'original_publication_before_window':
            from .ingestion_lead_proof import verified_lead
            verified_lead(db, context)
        if hierarchy and decision['action'] == 'admit':
            from .ingestion_lead_admission import lead_employer
            employer = lead_employer(db, context, decision['notice_id'])
            if employer is None:
                raise RouteChanged('Opening PDF employer is not indexed under current official authority')
        else:
            employer = resolve_employer(db, publisher, context['record'], decision['notice_id']) if decision['action'] == 'admit' else None
        try_lock_admission_pool(db)
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        record = db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?' + suffix,
                            (context['source_id'], context['record_key'])).fetchone()
        if record is None or record['revision'] != context['record_revision']:
            raise RouteChanged('Record changed before admission')
        if decision['action'] != 'admit':
            _record_disposition(db, context, decision)
            _acknowledge_admission(db, job)
            return Acknowledged(decision['action'])
        key = _edition_key(context, decision, employer)
        workspace, merge = _choose_workspace(db, context, decision, employer, key)
        if auxiliary and workspace != decision['parent_workspace_id']:
            existing = db.execute('SELECT 1 FROM contest_workspaces WHERE id=?', (workspace,)).fetchone()
            if existing is None or canonical_workspace(db, workspace) != decision['parent_workspace_id']:
                raise RouteChanged('Auxiliary event cannot change the institutional edition workspace')
        existing_ids = [row['id'] for row in db.execute('SELECT id FROM contest_workspaces WHERE id IN (?,?)', (workspace, merge))]
        if existing_ids:
            lock_workspace_plan(db, workspace_plan(db, existing_ids))
        payload = _workspace_payload(context, decision, employer, workspace, key)
        changed = _persist_workspace(db, payload)
        if merge is not None:
            _request_identity_merge(db, repo, context, merge, workspace, payload, job['payload']['_ingestion_fence'])
        _bind_workspace_record(db, context, payload, changed)
        from .ingestion_hierarchy_context import retain_hierarchy_dependencies
        retain_hierarchy_dependencies(db, context, payload)
        retain_record_inventory(db, repo, context, payload)
        if hierarchy:
            from .ingestion_lead_admission import retain_lead_inventory
            if not retain_lead_inventory(db, repo, job, context, payload):
                return Acknowledged('awaiting_inspection_cpu')
        from .ingestion_container import request_container_inventory
        request_container_inventory(db, repo, context, payload, job['payload']['_ingestion_fence'])
        _acknowledge_admission(db, job)
    return Acknowledged('admitted')


def _edition_key(context, decision, employer):
    if decision['kind'] == 'edition' and employer is not None and decision['notice_id'] is not None:
        return 'edition:' + identity({'institution': employer['id'], 'notice': decision['notice_id']})
    return decision['kind'] + ':' + identity({'channel': context['channel_id'], 'record': context['record_key'],
        'notice': decision['notice_id'], 'authorization': decision['authorization_reference']})


def _choose_workspace(db, context, decision, employer, key):
    if hasattr(db, 'raw'):
        db.execute('SELECT pg_advisory_xact_lock(hashtext(?))', ('workspace-identity:' + key,))
    current = db.execute('SELECT id FROM contest_workspaces WHERE identity_key=?', (key,)).fetchone()
    previous = db.execute('''SELECT w.id,w.payload FROM workspace_record_links r JOIN contest_workspaces w ON w.id=r.workspace_id
        WHERE r.source_id=? AND r.record_key=? ORDER BY r.revision DESC LIMIT 1''',
        (context['source_id'], context['record_key'])).fetchone()
    compatible = False
    if previous is not None:
        old = json.loads(previous['payload'])
        compatible = (old.get('kind') == decision['kind'] and old.get('notice_id') in (None, decision['notice_id'])
            and old.get('institution_id') in (None, employer['id'] if employer is not None else None))
        if decision['kind'] == 'authorization' and old.get('authorization_reference') not in (None, decision['authorization_reference']):
            compatible = False
    if current is not None:
        merge = previous['id'] if compatible and previous['id'] != current['id'] and employer is not None and decision['notice_id'] is not None else None
        return current['id'], merge
    if compatible:
        return previous['id'], None
    return 'discovered-' + identity({'identity_key': key})[:24], None


def _workspace_payload(context, decision, employer, workspace, key):
    record, publisher = context['record'], context['publisher']
    confirmed = employer is not None and decision['notice_id'] is not None
    missing = ['it_roles', 'regime', 'workplace', 'current_registration_status']
    if not confirmed:
        missing.append('confirmed_edition_identity')
    if decision['original_published_at'] is None:
        missing.append('original_publication_date')
    inspection = context.get('inspection')
    quantity = None
    if decision['kind'] == 'authorization' and decision['authorization_reference'] is not None:
        from .ingestion_authorization_quantity import authorization_quantity
        text = record['title'] + '\n' + (record.get('excerpt') or '')
        quantity = authorization_quantity(text, decision['authorization_reference'])
    return {'id': workspace, 'identity_key': key, 'identity_state': 'confirmed' if confirmed else 'provisional',
        'kind': decision['kind'], 'title': record['title'], 'institution': employer['name'] if employer is not None else record.get('institution'),
        'institution_id': employer['id'] if employer is not None else None, 'institution_unconfirmed': employer is None,
        'notice_id': decision['notice_id'],
        'authorization_reference': decision['authorization_reference'], 'scope_verified': employer is not None,
        **({'authorization_quantity': quantity} if quantity is not None else {}),
        'source_url': record['url'], 'published_at': record.get('published_at'),
        'original_published_at': decision['original_published_at'], 'status': 'authorized' if decision['kind'] == 'authorization' else 'unknown',
        'details': {'geography': employer['scope']['geography'] if employer is not None else publisher['geography'],
                    'branch': employer['scope']['branch'] if employer is not None else publisher['branch'],
                    'scope_basis': 'verified_institution' if employer is not None else 'publisher_hint', 'notice_id': decision['notice_id']},
        'eligibility': {'status': 'unconfirmed', 'unknown_fields': missing}, 'ingestion_version': 2,
        'identity_evidence': {'source_id': context['source_id'], 'record_key': context['record_key'],
                              'record_revision': context['record_revision'], 'registry_id': context['registry_id'],
                              **({'employer': employer['evidence']} if employer is not None else {}),
                              **({'original_publication': decision['original_publication_evidence']}
                                 if decision['original_publication_evidence'] is not None else {}),
                              **({'lead_pdf': decision['lead_identity_evidence']} if 'lead_identity_evidence' in decision else {}),
                              **({'inspection': {key: inspection[key] for key in ('url', 'sha256', 'archive_key', 'selector', 'encoding_evidence')}}
                                 if inspection is not None else {})}}


def _persist_workspace(db, payload):
    previous = db.execute('SELECT identity_key,payload FROM contest_workspaces WHERE id=?', (payload['id'],)).fetchone()
    if previous is not None:
        old = json.loads(previous['payload'])
        # Admission owns identity, not facts already established by reconciliation.
        for field in ('status', 'eligibility', 'lifecycle', 'facts', 'processing', 'it_eligibility', 'regime', 'workplace',
                      'allocation_complete', 'allocation_evidence', 'catalog_decision'):
            if field in old:
                payload[field] = old[field]
        payload['details'] = {**old.get('details', {}), **payload['details']}
        if old.get('original_published_at') is not None and payload['original_published_at'] is None:
            payload['original_published_at'] = old['original_published_at']
            if 'original_publication' in old['identity_evidence']:
                payload['identity_evidence']['original_publication'] = old['identity_evidence']['original_publication']
        unknown = payload['eligibility']['unknown_fields']
        payload['eligibility']['unknown_fields'] = [name for name in unknown if not (
            name == 'original_publication_date' and payload['original_published_at'] is not None
            or name == 'confirmed_edition_identity' and payload['identity_state'] == 'confirmed')]
        if previous['identity_key'] != payload['identity_key']:
            db.execute('INSERT INTO workspace_identity_aliases VALUES (?,?,?,?) ON CONFLICT DO NOTHING',
                       (previous['identity_key'], payload['id'], encode(payload['identity_evidence']), int(time.time())))
        if old == payload:
            return False
    db.execute('''INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET identity_key=excluded.identity_key,payload=excluded.payload,updated_at=excluded.updated_at''',
        (payload['id'], payload['identity_key'], encode(payload), int(time.time())))
    retain_employer_dependencies(db, payload)
    if payload['kind'] == 'authorization':
        db.execute('''INSERT INTO workspace_authorizations VALUES (?,?,?,?) ON CONFLICT(id)
            DO UPDATE SET institution_id=excluded.institution_id,payload=excluded.payload''',
            ('authorization:' + payload['id'], payload['id'], payload['institution_id'], encode({
                'reference': payload['authorization_reference'], 'identity_evidence': payload['identity_evidence'],
                **({'quantity': payload['authorization_quantity']} if 'authorization_quantity' in payload else {})})))
    return True


def _request_identity_merge(db, repo, context, alias, canonical, payload, fence):
    old = locked_row(db, 'contest_workspaces', 'id', alias)
    source = json.loads(old['payload'])
    source.update(institution_id=payload['institution_id'], notice_id=payload['notice_id'], identity_state='confirmed')
    db.execute("UPDATE contest_workspaces SET payload=?,processing_state='merging' WHERE id=?", (encode(source), alias))
    proof = {'method': 'verified_record_identity', 'citations': [payload['identity_evidence']]}
    JobQueue(repo).enqueue('ingestion_merge', 'workspace_merge:' + alias, {'alias_id': alias, 'canonical_id': canonical,
        'proof': proof, 'source_id': context['source_id'], '_ingestion_fence': fence}, transaction=db)


def _bind_workspace_record(db, context, payload, changed):
    source, key, revision = context['source_id'], context['record_key'], context['record_revision']
    evidence = db.execute('''SELECT observation_id FROM discovery_record_observations WHERE
        source_id=? AND record_key=? AND revision=? ORDER BY observation_id DESC LIMIT 1''', (source, key, revision)).fetchone()
    if evidence is None:
        raise ValueError('Admitted record requires its original ledger observation')
    db.execute('INSERT INTO workspace_record_links VALUES (?,?,?,?) ON CONFLICT DO NOTHING', (source, key, revision, payload['id']))
    db.execute('''INSERT INTO workspace_publications VALUES (?,?,?,?,?) ON CONFLICT(workspace_id,url,source_id)
        DO UPDATE SET observation_id=excluded.observation_id,published_at=excluded.published_at''',
        (payload['id'], payload['source_url'], source, evidence['observation_id'], payload['published_at']))
    db.execute("UPDATE discovery_records SET workspace_id=?,outcome='admitted' WHERE source_id=? AND record_key=? AND revision=?",
               (payload['id'], source, key, revision))
    if changed:
        db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
            ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1''', (payload['id'],))
    elif ('unit_locator' in context['record'] and payload.get('catalog_decision', {}).get('reason')
          == 'official_identity_evidence_unavailable'):
        # A replay can revalidate the same literal act without changing its record revision.
        db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
            ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1
            WHERE ingestion_projection_requests.desired_generation=ingestion_projection_requests.applied_generation''', (payload['id'],))


def _record_disposition(db, context, decision):
    db.execute('UPDATE discovery_records SET outcome=?,updated_at=? WHERE source_id=? AND record_key=? AND revision=?',
        (decision['reason'], int(time.time()), context['source_id'], context['record_key'], context['record_revision']))


def _acknowledge_admission(db, job):
    verify_lease(db, job)
    db.execute("UPDATE worker_jobs SET state='succeeded',lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?", (int(time.time()), job['id']))
