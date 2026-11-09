"""Acquire finite institution listing recipes from observed, namespace-scoped HTML structure."""
import hashlib
import re
import time
from collections import Counter
from urllib.parse import parse_qs, urljoin, urlsplit

from collectors.banks import normalized
from collectors.listing_records import ListingTree, elements, _text, _hidden
from collectors.namespaces import url_in_namespace
from collectors.protocols import parse_html
from collectors.registry import validate_source
from collectors.sources import LIMIT, archive_response

LISTING_LABELS = {'concursos', 'concursos publicos', 'concursos e processos seletivos', 'concursos e seletivos'}
END_LABELS = {'fim dos resultados', 'fim da lista', 'fim da listagem', 'nao ha mais resultados'}


class InstitutionNamespaceViolation(ValueError):
    """Reject transport evidence outside the originally verified institution namespace."""


def acquire_institution_listing(entry, body, policy, result, fetch):
    """Propose a sampled typed reader while keeping unfinished pagination distinct from capability."""
    if (not isinstance(entry, dict) or entry.get('kind') != 'institution' or not isinstance(body, bytes)
            or not isinstance(policy, dict) or not isinstance(result, dict) or not callable(fetch)):
        raise ValueError('Invalid institution listing acquisition input')
    limit = min(policy['max_pages'], 3)
    deadline = time.monotonic() + min(60, policy['request_timeout_seconds'] * limit)
    try:
        from .ingestion_institution_cards import acquire_card_listing
        card_reader = acquire_card_listing(entry, body, policy, result, fetch, deadline)
        if card_reader is not None:
            definition, receipt, detail_sample = card_reader
            completed = _complete(entry, definition, [receipt], result, False, 'institution_card_sample_incomplete')
            result['listing_acquisition']['detail_sample'] = detail_sample
            return completed
        url, body, requested = _listing_entry(entry, body, policy, result, fetch, deadline)
        if url != entry['url']:
            card_reader = acquire_card_listing(entry, body, policy, result, fetch, deadline, listing_url=requested)
            if card_reader is not None:
                definition, receipt, detail_sample = card_reader
                completed = _complete(entry, definition, [receipt], result, False, 'institution_card_sample_incomplete')
                result['listing_acquisition']['detail_sample'] = detail_sample
                return completed
        definition = _definition(entry, url, body)
        pages, seen = [], set()
        for _ in range(limit):
            if url in seen:
                raise ValueError('institution_listing_pagination_cycle')
            seen.add(url)
            rows, metadata = _page_rows(body, definition, url)
            receipt = _receipt(url, body, rows, metadata, requested)
            pages.append(receipt)
            marker = _end_marker(body)
            if marker is not None:
                definition['config']['record_reader']['end'] = marker['selector']
                definition['config']['record_reader']['end_text'] = marker['text']
                return _complete(entry, definition, pages, result, True)
            url = metadata['next_url']
            if url is None:
                return _complete(entry, definition, pages, result, False, 'institution_listing_end_unconfirmed')
            if url in seen:
                raise ValueError('institution_listing_pagination_cycle')
            if len(pages) == limit:
                return _complete(entry, definition, pages, result, False, 'institution_listing_sample_continues')
            requested = url
            body = _fetch_page(requested, definition['url'], policy, result, fetch, deadline)
            url = _origin(body, requested, definition['url'])
        raise ValueError('institution_listing_sample_budget_exhausted')
    except InstitutionNamespaceViolation:
        raise
    except (ValueError, UnicodeError) as error:
        result['listing_acquisition'] = {'state': 'unsupported', 'reason': str(error)}
        return False


def _listing_entry(entry, body, policy, result, fetch, deadline):
    base = _origin(body, entry['url'], entry['url'])
    result['pages'][0].update(_transport(body), requested_url=entry['url'], url=base)
    tree = _tree(body)
    headings = [normalized(_text(node)) for node in elements(tree.root) if node.tag == 'h1']
    if len(headings) == 1 and any(headings[0] == label or headings[0].startswith(label + ' do ')
                                  or headings[0].startswith(label + ' da ') for label in LISTING_LABELS):
        return base, body, entry['url']
    links = {urljoin(base, node.attrs['href']) for node in _navigation_nodes(tree.root)
             if node.tag == 'a' and node.attrs.get('href') and normalized(_text(node)) in LISTING_LABELS}
    if len(links) != 1:
        raise ValueError('institution_listing_navigation_ambiguous')
    target = links.pop()
    if target.rstrip('/') == base.rstrip('/'):
        raise ValueError('institution_listing_navigation_self_reference')
    if not url_in_namespace(target, entry['url']):
        raise ValueError('institution_listing_navigation_outside_namespace')
    downloaded = _fetch_page(target, target, policy, result, fetch, deadline)
    return _origin(downloaded, target, target), downloaded, target


def _definition(entry, url, body):
    tree = _tree(body)
    roots = [node for node in elements(tree.root) if node.tag == 'main']
    if len(roots) != 1 or urlsplit(url).path in ('', '/'):
        raise ValueError('institution_listing_content_scope_unconfirmed')
    headings = [node for node in elements(roots[0]) if node.tag == 'h1']
    if len(headings) != 1 or not any(normalized(_text(headings[0])).startswith(label) for label in LISTING_LABELS):
        raise ValueError('institution_listing_heading_unconfirmed')
    cards = [node for node in elements(roots[0]) if node.tag == 'article']
    if not 1 <= len(cards) <= 200 or any(any(child.tag == 'article' for child in list(elements(card))[1:]) for card in cards):
        raise ValueError('institution_listing_record_scope_unconfirmed')
    tags = set()
    for card in cards:
        titles = [node for node in elements(card) if node.tag in ('h2', 'h3')]
        links = [node for node in elements(card) if node.tag == 'a' and node.attrs.get('href')]
        if len(titles) != 1 or len(links) != 1:
            raise ValueError('institution_listing_primary_link_ambiguous')
        tags.add(titles[0].tag)
    if len(tags) != 1:
        raise ValueError('institution_listing_title_structure_ambiguous')
    query = parse_qs(urlsplit(entry['url']).query, keep_blank_values=True)
    if any(len(values) != 1 for values in query.values()):
        raise ValueError('institution_listing_query_namespace_ambiguous')
    config = {'listing_tag': 'main', 'document': {'html_tag': 'main'}, 'record_reader': {
        'record': {'tag': 'article'}, 'link': {'tag': 'a'}, 'kind': 'contest_candidate',
        'fields': {'title': {'tag': tags.pop()}}}}
    if query:
        config['namespace_query'] = {key: values[0] for key, values in query.items()}
    issuer = _issuer_selector(cards)
    if issuer is not None:
        config['record_reader']['fields']['institution'] = issuer
    return validate_source({'url': url, 'label': entry['label'], 'adapter': 'html', 'role': 'institution',
        'jurisdiction': entry['jurisdiction'], 'branch': entry['branch'], 'geography': entry['geography'],
        'allowed_hosts': [urlsplit(url).hostname], 'path_prefix': urlsplit(url).path, 'config': config})


def _issuer_selector(cards):
    tags = set()
    for card in cards:
        declared = [node for node in elements(card) if node.attrs.get('itemprop') == 'hiringOrganization']
        if len(declared) > 1:
            return None
        if declared:
            tags.add(declared[0].tag)
    if len(tags) != 1:
        return None
    return {'tag': tags.pop(), 'where': {'itemprop': 'hiringOrganization'}}


def _page_rows(body, definition, url):
    rows, metadata = parse_html(body, definition, url)
    _qualified_rows(rows)
    return rows, metadata


def _qualified_rows(rows):
    if not 1 <= len(rows) <= 200 or any(not re.search(r'\b(?:concurso(?: publico)?|processo seletivo|edital|estagio|bolsista|selecao)\b', normalized(row['title'])) for row in rows):
        raise ValueError('institution_listing_rows_not_confirmed')


def _end_marker(body):
    roots = [node for node in elements(_tree(body).root) if node.tag == 'main']
    if len(roots) != 1:
        raise ValueError('institution_listing_content_scope_unconfirmed')
    nodes = list(elements(roots[0]))
    classes = Counter((node.tag, value) for node in nodes for value in set(node.attrs.get('class', '').split()))
    ids = Counter(node.attrs['id'] for node in nodes if node.attrs.get('id'))
    markers = []
    for node in nodes:
        if node.tag not in ('p', 'span', 'div') or normalized(_text(node)) not in END_LABELS:
            continue
        if node.attrs.get('id') and ids[node.attrs['id']] == 1:
            markers.append({'selector': {'tag': node.tag, 'id': node.attrs['id']}, 'text': _text(node)})
        else:
            labels = [value for value in node.attrs.get('class', '').split() if classes[node.tag, value] == 1]
            if len(labels) == 1:
                markers.append({'selector': {'tag': node.tag, 'class': labels[0]}, 'text': _text(node)})
    if len(markers) > 1:
        raise ValueError('institution_listing_terminal_marker_ambiguous')
    return markers[0] if markers else None


def _fetch_page(url, namespace, policy, result, fetch, deadline):
    if not url_in_namespace(url, namespace):
        raise ValueError('institution_listing_continuation_outside_namespace')
    timeout = min(policy['request_timeout_seconds'], deadline - time.monotonic())
    if timeout <= 0:
        raise ValueError('institution_listing_sample_deadline_exhausted')
    body = fetch(url, permission={'roots': [namespace], 'exact': []}, timeout=timeout, limit=LIMIT)
    if not isinstance(body, bytes) or not 1 <= len(body) <= LIMIT:
        raise ValueError('institution_listing_sample_body_invalid')
    actual = _origin(body, url, namespace)
    result['pages'].append({'url': actual, 'requested_url': url, 'sha256': hashlib.sha256(body).hexdigest(),
        'archive_key': archive_response('validation_pages', body, hashlib.sha256(body).hexdigest()), **_transport(body)})
    return body


def _receipt(url, body, rows, metadata, requested):
    return {'url': url, 'requested_url': requested, **_transport(body), 'sha256': hashlib.sha256(body).hexdigest(),
        'archive_key': archive_response('validation_pages', body, hashlib.sha256(body).hexdigest()),
        'raw_rows': len(rows), 'next_url': metadata['next_url'], 'exhaustion': metadata['exhaustion'],
        'records': [{key: row[key] for key in ('record_key', 'title', 'url', 'institution', 'published_at', 'original_published_at', 'excerpt', 'field_evidence')} for row in rows]}


def _complete(entry, definition, pages, result, complete, reason='institution_listing_structure_verified'):
    for receipt in pages:
        from collectors.archive import read_public_archive
        from collectors.html_encoding import restore_html_body
        _, body = read_public_archive(receipt['archive_key'], receipt['sha256'], LIMIT)
        body = restore_html_body(body, receipt)
        rows, metadata = _page_rows(body, definition, receipt['url'])
        receipt.update(exhaustion=metadata['exhaustion'])
    if complete and pages[-1]['exhaustion'] != 'explicit_end':
        raise ValueError('institution_listing_terminal_evidence_unconfirmed')
    entry['proposed_definition'] = definition
    entry['reader_template'] = definition
    result.update(status='sample_validated', reason=reason, enumeration_verified=True,
        document_extraction_verified=False, listing_url=definition['url'],
        listing_receipt={'pages': pages, 'complete': complete, 'scope': 'observed_listing_sample',
                         'next_url': pages[-1]['next_url']},
        listing_acquisition={'state': 'verified', 'policy': 1})
    return True


def _transport(body):
    retained = {}
    for name in ('http_evidence', 'browser_evidence'):
        evidence = getattr(body, name, None)
        if evidence is not None:
            if not isinstance(evidence, dict):
                raise ValueError('Invalid institution transport evidence')
            retained[name] = evidence
    return retained


def _origin(body, requested, namespace):
    evidence = _transport(body)
    http = evidence.get('http_evidence', {})
    if 'url' in http and http['url'] != requested:
        raise InstitutionNamespaceViolation('Institution transport request identity changed')
    final = http.get('final_url', requested)
    browser = evidence.get('browser_evidence', {})
    if (not url_in_namespace(final, namespace) or 'url' in browser
            and not url_in_namespace(browser['url'], namespace)):
        raise InstitutionNamespaceViolation('Institution response left its verified namespace')
    if 'url' in browser:
        if 'final_url' in http and browser['url'] != final:
            raise ValueError('Institution browser and HTTP base URLs disagree')
        return browser['url']
    return final


def _tree(body):
    tree = ListingTree()
    from collectors.html_encoding import strict_html
    tree.feed(strict_html(body))
    return tree


def _navigation_nodes(root):
    pending = [root]
    while pending:
        node = pending.pop()
        if node.tag in ('footer', 'script', 'style', 'template', 'noscript') or _hidden(node):
            continue
        yield node
        pending.extend(child for child in reversed(node.children) if not isinstance(child, str))
