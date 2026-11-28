"""Bind operator case decisions to their current original-source evidence."""

from datetime import date
import re
from uuid import UUID

from rebuild.extraction.queue import _authorize, _context, _identity
from rebuild.core.encoding import canonical, digest
from rebuild.repair.header_store import _review_binding, _row as header_row
from rebuild.repair.mixed import _stored as mixed_region
from rebuild.repair.verification_binding import retained


def _layout(connection, decision):
    row = connection.execute('''SELECT layout_candidate_id FROM public.dentro_iaia_layout_qualification
        WHERE decision_id=%s''', (decision,)).fetchone()
    if row is None:
        raise ValueError('Current immutable layout candidate required')
    return row[0]


def gap_anchor(connection, value, prepared):
    """Identify the exact physical gap across run and decision-policy revisions."""
    gap, page = value['gap'], value['page']
    kind, document = gap['kind'], value['source_context']['content_digest']
    if kind == 'header':
        left, right, left_id, right_id, scope = connection.execute('''SELECT left_page,right_page,
            left_qualification_id,right_qualification_id,scope FROM public.dentro_iaia_header_correspondence
            WHERE header_id=%s''', (gap['header_id'],)).fetchone()
        locator = [left, right, _layout(connection, left_id), _layout(connection, right_id), scope]
    elif kind == 'cell':
        locator = [page, _layout(connection, gap['qualification_id']), gap['table'], gap['cell']]
    elif kind == 'mixed_failure':
        locator = [page, mixed_region(connection, gap['region_id'])['request']]
    else:
        mixed = gap['mixed_region_id']
        request = mixed_region(connection, mixed)['request'] if mixed is not None else None
        region = ([gap['ocr_candidate_id'], gap['start_word'], gap['end_word']] if kind == 'ocr_words'
                  else prepared['candidate']['requested_crop'])
        locator = [page, request, region]
    return [1, document, kind, locator]


def attempt_token(value):
    """Parse a canonical bounded dispatch lease-token reference."""
    if not isinstance(value, str) or len(value) != 36:
        raise ValueError('Canonical dispatch lease token required')
    token = UUID(value)
    if str(token) != value:
        raise ValueError('Canonical dispatch lease token required')
    return token


def charged_attempt(connection, intent, token, dimensions):
    """Read one exact completed or no-longer-active charged dispatch, including its original alias."""
    token = attempt_token(token)
    row = connection.execute('''SELECT d.physical_key,d.intent_id,d.lifetime_attempt,d.outcome,d.candidate_id,
        original.physical_key,e.lease_token=%s AND e.expires_at>clock_timestamp(),
        c.content_digest,c.page,c.profile_digest,c.profile,c.candidate,original.profile,original.input
        FROM public.dentro_iaia_vision_dispatch_record d
        JOIN public.dentro_iaia_vision_pixel_intent original ON original.intent_id=d.intent_id
        JOIN public.dentro_iaia_native_execution_lease e ON e.cache_key=d.physical_key
        LEFT JOIN public.dentro_iaia_pixel_verification_candidate c ON c.candidate_id=d.candidate_id
        WHERE d.lease_token=%s FOR UPDATE OF d''', (token, token)).fetchone()
    if row is None:
        raise ValueError('Unknown charged dispatch attempt')
    (physical, original_id, lifetime, outcome, candidate_id, original_physical, live,
     document, page, profile_digest, candidate_profile, candidate, original_profile, original_input) = row
    if (physical != intent['physical_key'] or original_physical != physical or lifetime is None
            or outcome in ('waiting', 'unavailable') or live is True):
        raise ValueError('Current intent requires an inactive exact charged dispatch attempt')
    source = intent['input']
    physical_fields = ('document_sha256', 'page', 'target', 'context', 'profile_digest')
    if (digest(canonical({'profile': original_profile, 'input': original_input})) != original_id
            or canonical([original_input[key] for key in physical_fields]) != canonical([source[key] for key in physical_fields])):
        raise ValueError('Original charged intent differs from its exact physical input')
    if candidate_id is not None:
        if ((document, page, profile_digest) != (source['document_sha256'], source['page'], source['profile_digest'])
                or canonical(candidate_profile) != canonical(intent['profile'])
                or digest(canonical({'profile': candidate_profile, 'candidate': candidate})) != candidate_id):
            raise ValueError('Charged candidate differs from its exact physical input')
        retained(candidate, {'content_digest': document, 'page': page}, source, intent['profile'], dimensions)
    return {'intent_id': intent['intent_id'], 'lease_token': str(token), 'physical_key': physical,
            'dispatch_intent_id': original_id, 'lifetime_attempt': lifetime, 'outcome': outcome, 'candidate_id': candidate_id}


def _native_span(connection, run, page, start, stop):
    row = connection.execute('''SELECT n.candidate_id,d.decision_id,(SELECT jsonb_agg(word ORDER BY ord)
        FROM jsonb_array_elements(n.candidate->'words') WITH ORDINALITY t(word,ord) WHERE ord>%s AND ord<=%s)
        FROM public.dentro_iaia_native_page_work w JOIN public.dentro_iaia_native_decision d USING(decision_id)
        JOIN public.dentro_iaia_native_candidate n ON n.candidate_id=d.candidate_id
        WHERE w.run_id=%s AND w.page=%s AND w.state='done' AND d.policy_revision=%s
        AND n.content_digest=%s AND n.page=w.page AND d.decision->>'state'='native_evidence' ''',
        (start, stop, run['run_id'], page, run['policy_revision'], run['content_digest'])).fetchone()
    if row is None or row[2] is None or len(row[2]) != stop - start or len(canonical(row[2])) > 8192:
        raise ValueError('Exact bounded current accepted native word span required')
    words = [word['text'] for word in row[2]]
    reference = {'run_id': run['run_id'], 'document_sha256': run['content_digest'], 'page': page, 'start': start, 'stop': stop,
                 'native_candidate_id': row[0], 'native_decision_id': row[1], 'literal_sha256': digest(canonical(words))}
    return reference, words, [word['bbox'] for word in row[2]]


def _qualified_run(connection, run_id):
    _identity(run_id)
    run = _context(connection, run_id)
    _authorize(connection, run)
    row = connection.execute('SELECT inputs FROM public.dentro_iaia_listing_scan WHERE scan_id=%s',
                             (run['scan_id'],)).fetchone()
    if row is None or row[0]['adapter'] != 'qualified-direct-pdf-v1':
        raise ValueError('Current separately C2-qualified exact issue required for this correction policy')
    direct = row[0]['direct']
    return {**run, 'run_id': run_id}, direct


def _span_ref(ref):
    if (type(ref) is not list or len(ref) != 3 or any(type(n) is not int for n in ref)
            or not 1 <= ref[0] <= 2000 or not 0 <= ref[1] < ref[2] <= 100000 or ref[2] - ref[1] > 96):
        raise ValueError('Bounded original native page and half-open word range required')


def _correction_targets(words, original, corrected, process, label):
    scope = ['PROCESSO', 'Nº', process]
    old = original.split() + scope + label
    new = corrected.split() + ['RETIFICA-SE'] + original.split() + ['NO'] + scope + ['QUANTO', 'A'] + label + ['PARA']
    if words[0] != old or words[1][:len(new)] != new or len(words[1]) <= len(new):
        raise ValueError('Exact reviewed act, process and operative claim wording required')
    replacement = words[1][len(new):]
    if (label != ['PRAZO', 'DE', 'INSCRIÇÃO'] or len(replacement) != 1
            or not re.fullmatch(r'[0-9]{2}/[0-9]{2}/[0-9]{4}', replacement[0])):
        raise ValueError('Current correction policy requires one explicit replacement registration date')
    day, month, year = (int(part) for part in replacement[0].split('/'))
    date(year, month, day)
    return digest(canonical(replacement))


def _gap_crop(value):
    if value['gap']['kind'] == 'mixed_failure':
        return value['deterministic_refs']['request']['crop']
    if value['gap']['kind'] in ('ocr_words', 'ocr_region') and value['geometry'] is not None:
        return value['geometry']['target']
    raise ValueError('Current correction policy requires a physical gap with a cited native claim label')


def header_continuity(connection, value, claims):
    """Cite the active exact D3 boundary review for the sole header-continuity claim."""
    if (value['gap']['kind'] != 'header' or len(claims) != 1
            or claims[0] != {'claim_id': 'header.continuity', 'label': ['CONTINUIDADE', 'DO', 'CABEÇALHO']}):
        raise ValueError('A single exact header-continuity claim is required')
    identity = value['gap']['header_id']
    row = header_row(connection, value['run_id'], identity)
    review_id, review, revoked = row[10:13]
    if (review_id is None or revoked is not None or digest(canonical([identity, review])) != review_id
            or review.get('binding') != _review_binding(identity, row)
            or review.get('kind') != 'reviewed_split_header_boundary'):
        raise ValueError('Active exact reviewed header continuity is required')
    return {'header_id': identity, 'review_id': review_id, 'claim_id': claims[0]['claim_id']}


def official_correction(connection, value, claims, reference):
    """Resolve a narrow same-issuer, same-process correction from independently current native evidence."""
    if (len(claims) != 1 or claims[0]['claim_id'] != 'registration.deadline' or type(reference) is not dict
            or set(reference) != {'run_id', 'process', 'original_span', 'correction_span'}
            or not isinstance(reference['process'], str)
            or not re.fullmatch(r'[0-9]{5}\.[0-9]{6}/[0-9]{4}-[0-9]{2}', reference['process'])):
        raise ValueError('Single affected claim and exact reviewed correction references required')
    original_span, new_span = reference['original_span'], reference['correction_span']
    _span_ref(original_span)
    _span_ref(new_span)
    original, old_policy = _qualified_run(connection, value['run_id'])
    later, new_policy = _qualified_run(connection, reference['run_id'])
    old, new = old_policy['policy']['reader'], new_policy['policy']['reader']
    if (original_span[0] != value['page'] or original['publication_id'] == later['publication_id']
            or original['content_digest'] == later['content_digest'] or old['publication_date'] >= new['publication_date']
            or old_policy['policy']['institution']['institution_id'] != new_policy['policy']['institution']['institution_id']
            or not new['act_identifier'].startswith('RETIFICAÇÃO ')):
        raise ValueError('Distinct later correction from the same C2-qualified issuer required')
    left, left_words, boxes = _native_span(connection, original, *original_span)
    right, right_words, _ = _native_span(connection, later, *new_span)
    label = claims[0]['label']
    checksum = _correction_targets((left_words, right_words), old['act_identifier'], new['act_identifier'],
                                   reference['process'], label)
    x0, y0, x1, y1 = _gap_crop(value)
    if not any(max(x0, a) < min(x1, c) and max(y0, b) < min(y1, d) for a, b, c, d in boxes[-len(label):]):
        raise ValueError('Original cited claim label falls outside the assessed physical gap')
    return {'reference': reference, 'claim_id': claims[0]['claim_id'], 'original': left, 'correction': right,
            'original_qualification': old_policy['qualification_id'], 'correction_qualification': new_policy['qualification_id'],
            'original_publication': original['publication_id'], 'correction_publication': later['publication_id'],
            'correction_publication_date': new['publication_date'], 'corrected_literal_sha256': checksum}
