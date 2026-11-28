"""Discover dated public attachments from a retained Diário notice, with bounded gaps."""
from collections import deque
from datetime import date
import http.client
import re
import time
from urllib.parse import urlsplit
from rebuild.blind.handoff_card import CTA, card_headings
from rebuild.blind.handoff_charset import declared_charset, verify_meta
from rebuild.blind.handoff_html import ListingHTML
from rebuild.core.text import normalized
from rebuild.blind.handoff_identity import _document_evidence, _event_authority, _redirect_event_urls
from rebuild.blind.handoff_parent_lead import opening_referral
from rebuild.blind.handoff_pdf_limits import HTML_BYTES, INVOCATION_BYTES, RANGE_PDF_BYTES, reserve_task
from rebuild.blind.handoff_transport import DIRECT_RECEIPT, validate_hops
from rebuild.blind.handoff_trust import edge_allowed, scope_for, validate_policy
from rebuild.core.urls import canonical_url
from rebuild.evidence.spool import PdfSpool, ResponseLimit
from rebuild.events.transport import fetch
from rebuild.core.encoding import digest
from rebuild.core.encoding import canonical

DEFAULT_LIMITS = {'requests': 24, 'depth': 7, 'bytes': INVOCATION_BYTES,
                  'response_bytes': HTML_BYTES, 'seconds': 90, 'links': 1000}


class _StaticHandoffHTML(ListingHTML):
    def handle_starttag(self, tag, attrs):
        if tag == 'input':
            # Archive readers can select form inputs by name. Static handoff uses links only.
            attrs = [(name, value) for name, value in attrs if name != 'name']
        super().handle_starttag(tag, attrs)


def notice_urls(text):
    """Read HTTPS or printed www addresses, including a line break after www."""
    if not isinstance(text, str) or not 0 < len(text) <= 100000:
        raise ValueError('Bounded retained notice text required')
    pattern = r'(?:https?://|www\.\s*)[A-Za-z0-9.-]+(?:/[^\s<>"\']*)?'
    result = []
    for match in re.finditer(pattern, text):
        printed = re.sub(r'(?<=www\.)\s+', '', match.group()).rstrip('.,;:)')
        value = printed if '://' in printed else 'https://' + printed
        try:
            url, error = canonical_url(value), None
        except ValueError as failure:
            url, error = value, str(failure)
        result.append({'url': url, 'start': match.start(), 'end': match.end(), 'text': match.group(), 'error': error})
    return result


def _event_terms(text, links, policy):
    """Derive issuer-domain tokens and normalized edital identities from notice evidence."""
    issuers, editions = set(), set()
    for link in links:
        if link['error']:
            continue
        if not any(scope['kind'] == 'institution' and urlsplit(scope['url']).hostname == urlsplit(link['url']).hostname
                   for scope in policy['scopes']):
            continue
        parts = urlsplit(link['url']).hostname.split('.')
        issuers.add(next(part for part in parts if part != 'www'))
    for number, year in re.findall(r'(?:edital|concurso)(?:\s+n[ºo°.]*)?\s*(\d{1,4})\s*/\s*(\d{4})', normalized(text)):
        editions.add(str(int(number)) + '/' + year)
    return {'issuers': issuers, 'editions': editions}


def _matches_event(text, terms):
    """Match a whole issuer token or edital identity, tolerating zero padding."""
    value = normalized(text)
    value = re.sub(r'\b0*(\d+)\s*/\s*(\d{4})\b', lambda m: str(int(m[1])) + '/' + m[2], value)
    return any(re.search(r'(?<![a-z0-9])' + re.escape(term) + r'(?![a-z0-9])', value)
               for term in terms['editions'])


def _matches_issuer(text, terms):
    return any(re.search(r'(?<![a-z0-9])' + re.escape(term) + r'(?![a-z0-9])', normalized(text))
               for term in terms['issuers'])


def _edition_identities(value):
    return {str(int(number)) + '/' + year for number, year in
            re.findall(r'(?:edital|concurso)(?:\s+(?:publico|n[ºo°.]*))*\s*(\d{1,4})\s*/\s*(\d{4})', normalized(value))}


def _validate_inputs(notice, policy, window, limits, fetcher, directory=False):
    """Require a retained notice identity and fixed bounded acquisition inputs."""
    validate_policy(policy)
    fields = {'url', 'sha256', 'text', 'locator'}
    if (not isinstance(notice, dict) or set(notice) != fields
            or not isinstance(notice['sha256'], str) or not re.fullmatch('[a-f0-9]{64}', notice['sha256'])
            or not isinstance(notice['locator'], dict) or len(notice['locator']) > 12):
        raise ValueError('Notice URL, content digest, exact text and locator required')
    if scope_for(policy, notice['url'])['kind'] != ('institution' if directory else 'notice'):
        raise ValueError('Notice must be supplied by an approved Diário source')
    notice_urls(notice['text'])
    if (not isinstance(window, tuple) or len(window) != 2 or any(type(value) is not str for value in window)
            or tuple(date.fromisoformat(value).isoformat() for value in window) != window or window[0] > window[1]):
        raise ValueError('Inclusive canonical date window required')
    if (not isinstance(limits, dict) or set(limits) != set(DEFAULT_LIMITS)
            or any(type(value) is not int or not 1 <= value <= DEFAULT_LIMITS[key] for key, value in limits.items())
            or not callable(fetcher)):
        raise ValueError('Bounded handoff limits and fetcher required')


def _validated_size(receipt, url, allowance, policy=None, *, stream_pdf=False, redirects='scoped'):
    """Validate acquired bytes before deriving links or recording attachment content."""
    if policy is not None:
        validate_hops(receipt, url, policy, redirects=redirects)
    if policy is None and (not isinstance(receipt, dict) or receipt.get('requested_url') != url or receipt.get('url') != url
            or receipt.get('hops') != [{'url': url, 'status': 200}]):
        raise ValueError(DIRECT_RECEIPT)
    raw = receipt.get('raw')
    spool = receipt.get('pdf_spool')
    if isinstance(raw, bytes):
        limit = min(allowance, HTML_BYTES) if receipt.get('content_type') == 'text/html' else allowance
        if len(raw) > limit:
            raise ResponseLimit(limit, observed=limit + 1)
    if spool is not None:
        if (not stream_pdf or not isinstance(spool, PdfSpool) or raw is not None
                or receipt.get('content_type') != 'application/pdf' or receipt.get('sha256') != spool.content_digest
                or not 0 < spool.size <= allowance or type(receipt.get('transport_bytes')) is not int
                or not spool.size <= receipt['transport_bytes'] <= allowance):
            raise ValueError('Invalid bounded streamed PDF receipt')
        return spool.size
    if 'transport_bytes' in receipt and (type(receipt['transport_bytes']) is not int
            or not isinstance(raw, bytes) or not len(raw) <= receipt['transport_bytes'] <= allowance):
        raise ValueError('Invalid bounded transport byte accounting')
    if (not isinstance(raw, bytes) or not raw
            or receipt.get('sha256') != digest(raw)
            or receipt.get('content_type') not in ('text/html', 'application/pdf')):
        raise ValueError('Source bytes, digest or supported media type differs')
    if receipt['content_type'] == 'application/pdf' and not raw.startswith(b'%PDF-'):
        raise ValueError('Attachment is not a PDF body')
    return len(raw)


def _accepted_receipt(receipt, url, allowance, policy=None):
    _validated_size(receipt, url, allowance, policy)
    return receipt['raw']


def _classify_link(row, task, terms, target, window, url):
    # Date inheritance is confined to a dated document's intermediary chain.
    # An event page's header/publication date must never date all its children.
    stamp = row['date'] or task['date']
    if row['date_error'] or row['ambiguous_date']:
        raise ValueError(row['date_error'] or 'Ambiguous attachment-row date')
    if stamp and not window[0] <= stamp <= window[1]:
        return None
    heading = row.get('card_heading')
    context = (heading or row['caption']) + ' ' + row['href']
    identities = _edition_identities(heading or row['row'])
    if terms['editions'] and identities and not identities <= terms['editions']:
        return None
    matched = _matches_event(context, terms) and (task['issuer_bound'] or _matches_issuer(context, terms))
    document_link = _document_evidence({**row, 'caption': ''} if heading else row, url, target)
    if heading and (target['kind'] != 'organizer' or document_link):
        raise ValueError('Static event card requires an approved organizer event link')
    event = task['event'] or matched
    _event_authority(row, task, url, target, matched)
    if row['next']:
        return {'date': None, 'event': task['event'], 'kind': 'pagination'}
    if event and stamp:
        return {'date': stamp, 'event': True, 'kind': 'document'}
    if event and matched and not document_link:
        return {'date': None, 'event': True, 'kind': 'event'}
    if event and document_link:
        return {'date': None, 'event': True, 'kind': 'undated_document'}
    if (task['depth'] == 0 and target['kind'] == 'institution'
            and re.search(r'concurso(?:s)? publico|processo(?:s)? seletivo', normalized(context))):
        return {'date': None, 'event': False, 'kind': 'navigation'}
    return None


def _retain_discovery(row, task, state, receipt, url, kind):
    document_id = task.get('document_id')
    if kind['kind'] != 'document':
        return document_id
    provider = row.get('provider_id')
    namespace = scope_for(state['policy'], receipt['url'])['url'] if provider else None
    if document_id is None or row['date'] and row['date'] != task['date']:
        identity = (namespace + '\n' + provider['protocol'] + '\n' + provider['id']) if provider else url
        document_id = digest((identity + '\n' + kind['date']).encode())
    if document_id not in state['documents']:
        state['documents'][document_id] = {
            'publication_id': document_id, 'official_url': url, 'title': row['caption'],
            'publication_date': kind['date'], 'date_origin': row.get('date_origin', 'row_text'), 'listing_sha256': receipt['sha256'],
            'listing_url': receipt['url'], 'listing_row': row['row'],
            'candidate_kind': 'attachment', 'admission_status': 'unlabelled',
            'download_status': 'discovered', 'attachments': [], 'provider_id': provider,
            'provider_site': 'https://' + urlsplit(receipt['url']).netloc if provider else None,
            'provider_namespace': namespace, 'listing_origins': [],
            'notice_sha256': state['notice']['sha256'], 'notice_locator': state['notice']['locator']}
    origin = {'official_url': url, 'listing_url': receipt['url'], 'listing_sha256': receipt['sha256'], 'listing_row': row['row']}
    if origin not in state['documents'][document_id]['listing_origins']:
        state['documents'][document_id]['listing_origins'].append(origin)
    return document_id


def _follow_row(row, receipt, task, state):
    terms = task.get('terms', state['terms'])
    heading = row.get('card_heading')
    context = normalized((heading or row['caption']) + ' ' + row['href'])
    if not (row['date'] or row['date_error'] or row['ambiguous_date'] or row['next']
            or _matches_event(context, terms)
            or state.get('directory') or task['event']
            or re.search(r'concurso(?:s)? publico|processo(?:s)? seletivo|\.pdf|download|arquivo|anexo|documento|visualizar|detalhe|clique|acesse', context)):
        return False
    url = canonical_url(row['href'], task['url'])
    target = edge_allowed(state['policy'], task['url'], url)
    kind = _classify_link(row, task, terms, target, state['window'], url)
    if state.get('directory') and not task['event']:
        from rebuild.blind.handoff_directory import directory_edge
        kind = directory_edge(row, task, target, state['window'])
    if kind and 'editions' in kind:
        terms = {**terms, 'editions': set(kind.pop('editions'))}
    if kind is None:
        return False
    event_urls = task['event_urls']
    if kind['event'] and (not task['event'] or kind['kind'] == 'event'):
        event_urls = tuple(dict.fromkeys((*event_urls, url)))
    edge = {'parent_url': task['url'], 'parent_sha256': receipt['sha256'], 'url': url,
            'caption': row['caption'], 'row': row['row'], 'event_urls': list(event_urls), **kind}
    if heading:
        edge['card_heading'] = heading
    state['edges'].append(edge)
    document_id = _retain_discovery(row, task, state, receipt, url, kind)
    if kind['kind'] == 'undated_document':
        reason = ('Restricted listing has no evidenced publication date; not requested' if target['kind'] == 'restricted'
                  else 'Attachment/publication date unavailable in its row; not requested')
        state['gaps'].append({'url': url, 'reason': reason, 'kind': 'incomplete'})
        return True
    if target['kind'] == 'restricted':
        if document_id is not None:
            state['documents'][document_id]['access_status'] = 'restricted_listing_only'
        else:
            state['gaps'].append({'url': url, 'reason': 'Restricted listing has no evidenced publication date; not requested', 'kind': 'incomplete'})
        return True
    if row.get('provider_id') and document_id is not None and state['documents'][document_id]['download_status'] == 'acquired':
        return True
    _enqueue(state, {'url': url, 'parent': task['url'], 'depth': task['depth'] + 1, 'terms': terms,
                    'issuer_bound': task['issuer_bound'] or target['kind'] == 'institution',
                    'event_urls': event_urls, 'document_id': document_id, **kind})
    return True


def _organizer_card(parser, task, state):
    if (not state.get('durable') or task['event']
            or scope_for(state['policy'], task['url'])['kind'] != 'organizer'):
        return None
    terms = task.get('terms', state['terms'])
    candidates = [(href, heading) for href, heading in card_headings(parser)
                  if len(identities := _edition_identities(heading)) == 1
                  and identities <= terms['editions'] and _matches_issuer(heading, terms)]
    return candidates[0] if len(candidates) == 1 else None


def _expand_html(receipt, task, state):
    task = {**task, 'url': receipt['url']}
    declared = None
    if ('http_content_type' in receipt and (state.get('directory')
            or state.get('durable') and task.get('kind') == 'event'
            and scope_for(state['policy'], task['url'])['kind'] == 'organizer')):
        declared = declared_charset(receipt['http_content_type'])
    parser = _StaticHandoffHTML(receipt['raw'].decode(declared or 'utf-8'))
    if declared is not None:
        verify_meta(parser.nodes, declared)
    if state.get('directory') and not task['event']:
        from rebuild.blind.handoff_directory import event_heading

        if event_heading(parser):
            task = {**task,'event':True,'event_urls':(task['url'],)}
    card = _organizer_card(parser, task, state)
    useful, parents = 0, []
    for row in parser.rows(task['url']):
        if task['event'] and row['chrome']:
            continue
        if (card is not None and row['href'] == card[0] and not row['chrome']
                and normalized(row['caption']) in CTA
                and not (row['date'] or row['date_error'] or row['ambiguous_date'] or row['next'])):
            row['card_heading'] = card[1]
        if state.get('directory') and not task['event']:
            from rebuild.blind.handoff_directory import NAVIGATION
            caption = normalized(row['caption']).lstrip('• ')
            if not (re.search(NAVIGATION, caption) or re.search(r'edital|(?:concurso|processoseletivo)/', normalized(row['caption'] + ' ' + row['href']))):
                continue
        state['links'] += 1
        if state['links'] > state['limits']['links']:
            state['gaps'].append({'url': task['url'], 'reason': 'Link budget exhausted', 'kind': 'bounded'})
            break
        try:
            if task['event'] and task['issuer_bound']:
                parent = opening_referral(row, receipt['url'], state['policy'])
                if parent is not None and parent not in parents:
                    parents.append(parent)
            useful += _follow_row(row, receipt, task, state)
        except ValueError as error:
            # Rejected source edges remain inspectable beside accepted records.
            state['gaps'].append({'url': row['href'], 'parent_url': task['url'],
                                  'reason': str(error), 'kind': 'blocked'})
    if len(parents) == 1:
        state.setdefault('parent_opening_referrals', {})[receipt['url']] = {
            **parents[0], 'listing_url': receipt['url'], 'listing_sha256': receipt['sha256'],
        }
    if state.get('directory'):
        from rebuild.blind.handoff_directory import frontier_priority
        state['queue'] = deque(sorted(state['queue'], key=lambda queued: frontier_priority(queued, state['window'])))
    if not useful:
        state['gaps'].append({'url': task['url'], 'reason': 'No supported dated/event edges; JavaScript not executed' if parser.scripts
                              else 'No supported dated/event edges', 'kind': 'incomplete'})
    elif parser.scripts or parser.unsupported_controls:
        state['gaps'].append({'url': task['url'], 'reason': 'Scripts/forms/embedded controls unexecuted; dynamic additions and pagination unassessed',
                              'kind': 'incomplete'})


def _enqueue(state, task):
    if task['depth'] > state['limits']['depth']:
        state['gaps'].append({'url': task['url'], 'reason': 'Depth budget exhausted', 'kind': 'bounded'})
        return
    # Dates belong to an edge, so preserve separate dated origins for one URL.
    identity = (task['url'], task['date'], task['event'], task.get('document_id'), task['event_urls'])
    if state.get('durable'):
        identity = digest(canonical(identity))
    if identity not in state['queued']:
        state['queue'].append(task)
        state['queued'].add(identity)
    elif task.get('kind') == 'pagination':
        state['gaps'].append({'url': task['url'], 'reason': 'Pagination loop/repeated page', 'kind': 'incomplete'})


def _record_pdf(receipt, task, state):
    if not task['date']:
        state['gaps'].append({'url': task['url'], 'reason': 'PDF has no evidenced publication date', 'kind': 'incomplete'})
        return
    document = state['documents'][task['document_id']]
    attachment = {'url': task['url'], 'sha256': receipt['sha256'], 'status': 'acquired'}
    if attachment not in document['attachments']:
        document['attachments'].append(attachment)
    document['download_status'] = 'acquired'
    if len(document['attachments']) == 1:
        document.update(evidence_sha256=receipt['sha256'], content_id=receipt['sha256'])
    else:
        document.pop('evidence_sha256', None)
        document.pop('content_id', None)


def _visit(task, state):
    url = task['url']
    requests_before = state['requests']
    try:
        if url not in state['receipts']:
            if state['requests'] >= state['limits']['requests'] or state['bytes'] >= state['limits']['bytes']:
                raise TimeoutError('Request or byte budget exhausted')
            if time.monotonic() >= state['deadline']:
                raise TimeoutError('Handoff deadline exhausted')
            allowance, streaming = _response_plan(task, state)
            state['requests'] += 1
            # Reserve the allowance even on failed/partial I/O, whose bytes are unknown.
            state['bytes'] += allowance
            options = {'stream_pdf': streaming, 'redirects': 'direct'} if state.get('range_pdf') else {}
            receipt = state['fetcher'](url, [url], state['deadline'], max_bytes=allowance, **options)
            redirects = state.get('redirects', 'scoped')
            policy = state['policy'] if state['directory'] or redirects == 'navigation' else None
            size = _validated_size(receipt, url, allowance, policy, stream_pdf=streaming,
                                   redirects=redirects)
            if options and streaming and receipt['content_type'] == 'application/pdf' and 'pdf_spool' not in receipt:
                raise ValueError('Dated range PDF requires a verified stream')
            if state.get('directory') and task['depth'] == 0 and receipt['sha256'] != state['notice']['sha256']:
                raise ValueError('Directory root differs from retained seed evidence')
            state['bytes'] -= allowance - receipt.get('transport_bytes', size)
            state['receipts'][url] = receipt
        receipt = state['receipts'][url]
        if task['event'] and task.get('kind') == 'document' and receipt['content_type'] == 'text/html':
            # A dated document intermediary establishes its own resource query;
            # its children cannot replace that identity while inheriting its date.
            task = {**task, 'event_urls': tuple(dict.fromkeys((*task['event_urls'], url)))}
        task = {**task, 'event_urls': _redirect_event_urls(task, receipt)}
        if receipt['content_type'] == 'application/pdf':
            _record_pdf(receipt, task, state)
        else:
            _expand_html(receipt, task, state)
    except (OSError, ValueError, UnicodeError, http.client.HTTPException) as error:
        if state.get('durable') and isinstance(error, (OSError, http.client.HTTPException)):
            raise
        if state.get('durable') and url not in state['receipts']:
            raise
        if (state['directory'] and not state.get('durable') and isinstance(error, TimeoutError)
                and url not in state['receipts'] and state['requests'] > requests_before
                and url not in state['timeout_retries'] and state['requests'] < state['limits']['requests']
                and state['bytes'] < state['limits']['bytes'] and time.monotonic() < state['deadline']):
            # Let sibling links advance before spending one more attempt on the same verified URL.
            state['timeout_retries'].add(url)
            state['queue'].append(task)
            return
        bounded = isinstance(error, TimeoutError) or 'byte limit' in str(error).lower()
        if task.get('document_id') and state['documents'][task['document_id']]['download_status'] != 'acquired':
            state['documents'][task['document_id']]['download_status'] = 'bounded' if bounded else 'blocked'
        state['gaps'].append({'url': url, 'parent_url': task['parent'], 'reason': str(error)[:300],
                              'kind': 'bounded' if bounded else 'blocked'})


def _response_plan(task, state):
    remaining = state['limits']['bytes'] - state['bytes']
    if not state.get('range_pdf'):
        return min(state.get('task_allowance', state['limits']['response_bytes']), remaining), state.get('stream_pdf') is True
    allowance, streaming = reserve_task(task, state['documents'], 0, enabled=True, policy=state['policy'])
    limit = allowance if streaming else state['limits']['response_bytes']
    return min(limit, remaining), streaming


def _initial_state(notice, policy, window, limits, fetcher, directory):
    _validate_inputs(notice, policy, window, limits, fetcher, directory)
    links = notice_urls(notice['text'])
    state = {'notice': notice, 'policy': policy, 'window': window, 'limits': limits,
             'fetcher': fetcher, 'terms': _event_terms(notice['text'], links, policy), 'queue': deque(),
             'queued': set(), 'receipts': {}, 'documents': {}, 'edges': [], 'gaps': [], 'timeout_retries': set(),
             'directory': directory, 'requests': 0, 'bytes': 0, 'links': 0, 'deadline': time.monotonic() + limits['seconds']}
    if directory:
        links = [{'url': notice['url'], 'start': 0, 'end': len(notice['text']), 'text': notice['text'], 'error': None}]
    for link in links:
        try:
            target = edge_allowed(policy, notice['url'], link['url'])
            state['edges'].append({'parent_url': notice['url'], 'parent_sha256': notice['sha256'], **link,
                                   'kind': 'notice', 'locator': notice['locator']})
            _enqueue(state, {'url': link['url'], 'parent': notice['url'], 'depth': 0, 'event': False, 'date': None,
                            'event_urls': (),
                            'issuer_bound': target['kind'] == 'institution'})
        except ValueError as error:
            state['gaps'].append({**link, 'reason': str(error), 'kind': 'blocked'})
    return state


def discover(notice, policy, window, *, fetcher=fetch, limits=None, directory=False, range_pdf_budget=None):
    """Follow a notice-derived static official graph and return candidates plus every gap."""
    limits = dict(DEFAULT_LIMITS) if limits is None else limits
    state = _initial_state(notice, policy, window, limits, fetcher, directory)
    if range_pdf_budget is not None:
        if directory or type(range_pdf_budget) is not int or not 1 <= range_pdf_budget <= RANGE_PDF_BYTES:
            raise ValueError('Bounded notice PDF acquisition budget required')
        state['limits'] = {**state['limits'], 'bytes': range_pdf_budget}
        state['range_pdf'] = True
    while state['queue']:
        _visit(state['queue'].popleft(), state)
    if not state['documents']:
        state['gaps'].append({'url': notice['url'], 'reason': 'No dated attachments acquired', 'kind': 'incomplete'})
    status = 'bounded' if any(gap['kind'] == 'bounded' for gap in state['gaps']) else (
        'incomplete' if state['documents'] and state['gaps'] else 'blocked' if state['gaps'] else 'complete_supported_graph')
    return {'version': 1, 'status': status, 'notice': notice, 'window': list(window),
            'documents': list(state['documents'].values()), 'edges': state['edges'], 'gaps': state['gaps'],
            **({'parent_opening_referrals': list(state['parent_opening_referrals'].values())}
               if state.get('parent_opening_referrals') else {}),
            'acquired_documents': sum(document['download_status'] == 'acquired' for document in state['documents'].values()),
            'requests': state['requests'], 'reserved_bytes': state['bytes'],
            'receipts': {url: {key: value for key, value in receipt.items() if key not in ('raw', 'pdf_spool')}
                         for url, receipt in state['receipts'].items()}}, state['receipts']
