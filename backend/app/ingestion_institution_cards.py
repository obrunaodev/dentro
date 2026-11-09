"""Infer bounded declarative card readers from repeated official page structure."""
import re
from datetime import datetime
from collections import Counter
from urllib.parse import parse_qs, urljoin, urlsplit

from collectors.banks import normalized
from collectors.listing_records import Element, _hidden, _matches, _text
from collectors.namespaces import url_in_namespace
from collectors.protocols import parse_html
from collectors.registry import validate_source
from .ingestion_institution_listing import _origin, _receipt, _fetch_page, _transport, _tree

TITLE = re.compile(r'^(?:concurso|processo seletivo|edital|estagio|bolsista|selecao)\b')
PURPOSE = re.compile(r'^concursos?(?: publicos?)?(?: e (?:processos )?seletivos)?(?:\b|$)')
DETAIL = re.compile(r'^(?:mais detalhes|detalhes|ver detalhes|ver edital|ver concurso|saiba mais|inscricoes abertas|consultar)$')


def acquire_card_listing(entry, body, policy, result, fetch, deadline, listing_url=None):
    """Propose a generic recipe only when repeated cards and detail scope are evidenced."""
    requested = entry['url'] if listing_url is None else listing_url
    url = _origin(body, requested, entry['url'])
    tree = _tree(body)
    walked = list(_walk(tree.root))
    if not any(node.tag in ('h1', 'h2', 'h3', 'h4') and PURPOSE.match(normalized(_text(node))) for node, _ in walked):
        return None
    groups = _groups(walked)
    for selector, cards in groups:
        recipe = _card_recipe(cards, entry)
        if recipe is None:
            continue
        scope = _scope(walked, cards)
        if scope is None:
            continue
        definition = _definition(entry, url, scope, selector, recipe)
        pagination = _pagination_recipe(tree.root, entry['url'])
        if pagination is not None:
            definition['config']['record_reader'].update(pagination)
            definition = validate_source(definition)
        try:
            rows, metadata = parse_html(body, definition, url)
        except ValueError:
            continue
        if len(rows) != len(cards):
            continue
        evidence = entry.get('discovery_evidence', {})
        notice = evidence.get('notice_id') if evidence.get('method') == 'gazette_literal_competition_address' else None
        if notice is not None:
            from .ingestion_portal_edition import _card_notice
            matching = [row for row in rows if _card_notice(row['title']) == notice]
            regular = matching[0] if len(matching) == 1 else None
        else:
            regular = next((row for row in rows if re.search(r'\bconcurso publico\b', normalized(row['title']))), None)
        if regular is None:
            continue
        if policy['max_pages'] < 2:
            raise ValueError('institution_card_sample_budget_exhausted')
        result['pages'][-1].update(_transport(body), requested_url=requested, url=url)
        detail = _fetch_page(regular['url'], entry['url'], policy, result, fetch, deadline)
        selector = _document_scope(walked, cards, detail, regular, entry)
        if selector is None:
            raise ValueError('institution_card_detail_scope_unconfirmed')
        definition['config']['document'] = {'html_tag': selector['tag'], 'html_class': selector['class']}
        sample = {**result['pages'][-1], 'content_scope': selector,
                  'opening_date_observations': _opening_dates(detail, selector)}
        return definition, _receipt(url, body, rows, metadata, requested), sample
    return None


def _walk(root):
    pending = [(root, ())]
    while pending:
        node, trail = pending.pop()
        if node.tag in ('nav', 'header', 'footer', 'aside', 'script', 'style', 'template', 'noscript') or _hidden(node):
            continue
        yield node, trail
        pending.extend((child, (*trail, node)) for child in reversed(node.children) if isinstance(child, Element))


def _pagination_recipe(root, namespace):
    # A named navigation region and a literal next-link marker bound the proof.
    pending, navigations = [root], []
    while pending:
        node = pending.pop()
        if node.tag in ('header', 'footer', 'aside', 'script', 'style', 'template', 'noscript') or _hidden(node):
            continue
        if node.tag == 'nav' and node.attrs.get('aria-label'):
            navigations.append(node)
        pending.extend(child for child in node.children if isinstance(child, Element))
    candidates = []
    for nav in navigations:
        if sum(other.attrs['aria-label'] == nav.attrs['aria-label'] for other in navigations) != 1:
            continue
        links = [node for child in nav.children if isinstance(child, Element) for node, _ in _walk(child)
                 if node.tag == 'a' and node.attrs.get('href')]
        for link in links:
            marker = ('rel' if 'next' in link.attrs.get('rel', '').split() else
                      'aria-label' if normalized(link.attrs.get('aria-label', '')) in ('next', 'proxima', 'proximo') else None)
            if marker and url_in_namespace(urljoin(namespace, link.attrs['href']), namespace):
                literal = link.attrs[marker]
                if sum(node.attrs.get(marker) == literal for node in links) == 1:
                    candidates.append({'pagination_scope': {'tag': 'nav', 'where': {'aria-label': nav.attrs['aria-label']}},
                                       'pagination_next': {'tag': 'a', 'where': {marker: literal}}})
    return candidates[0] if len(candidates) == 1 else None


def _groups(walked):
    groups = {}
    for node, trail in walked:
        if node.tag not in ('article', 'section', 'div', 'li'):
            continue
        for cls in set(node.attrs.get('class', '').split()):
            groups.setdefault((node.tag, cls), []).append((node, len(trail)))
    values = []
    for (tag, cls), entries in groups.items():
        if 2 <= len(entries) <= 200:
            values.append(({'tag': tag, 'class': cls}, entries))
    values.sort(key=lambda item: (-len(item[1]), min(depth for _, depth in item[1]), item[0]['tag'], item[0]['class']))
    return [(selector, [node for node, _ in entries]) for selector, entries in values[:128]]


def _card_recipe(cards, entry):
    titles, issuers, anchors = [], [], []
    label = normalized(entry['label'])
    if not label:
        return None
    for card in cards:
        nodes = [node for node, _ in _walk(card)]
        title = [node for node in nodes if node.tag in ('p', 'h2', 'h3', 'h4') and TITLE.match(normalized(_text(node)))]
        issuer = [node for node in nodes if node.tag in ('p', 'h2', 'h3', 'h4') and label in normalized(_text(node))]
        links = [node for node in nodes if node.tag == 'a' and node.attrs.get('href')
                 and DETAIL.fullmatch(normalized(_text(node)))
                 and url_in_namespace(urljoin(entry['url'], node.attrs['href']), entry['url'])]
        if len(title) != 1 or len(issuer) != 1 or len(links) != 1 or title[0] is issuer[0]:
            return None
        titles.append(title[0])
        issuers.append(issuer[0])
        anchors.append(links[0])
    title, issuer, link = (_selector(cards, values) for values in (titles, issuers, anchors))
    if title is None or issuer is None or link is None:
        return None
    fields = {'title': title, 'institution': issuer}
    date = _explicit_date(cards)
    if date is not None:
        fields['published_at'] = date
    return {'record': None, 'link': link, 'kind': 'contest_candidate', 'fields': fields}


def _selector(cards, selected):
    tags = {node.tag for node in selected}
    if len(tags) != 1:
        return None
    tag = next(iter(tags))
    common = set(selected[0].attrs.get('class', '').split())
    for node in selected[1:]:
        common.intersection_update(node.attrs.get('class', '').split())
    options = [{'tag': tag, 'class': cls} for cls in sorted(common)] + [{'tag': tag}]
    for selector in options:
        if all([node for node, _ in _walk(card) if _matches(node, selector)] == [expected]
               for card, expected in zip(cards, selected, strict=True)):
            return selector
    return None


def _explicit_date(cards):
    matches = [[node for node, _ in _walk(card) if node.tag == 'time'
                and node.attrs.get('itemprop') == 'datePublished' and node.attrs.get('datetime')] for card in cards]
    if not any(matches) or any(len(items) > 1 for items in matches):
        return None
    tags = {items[0].tag for items in matches if items}
    if tags != {'time'}:
        return None
    return {'tag': 'time', 'where': {'itemprop': 'datePublished'}, 'attribute': 'datetime'}


def _scope(walked, cards):
    trails = {id(node): trail for node, trail in walked}
    paths = [(*trails[id(node)], node) for node in cards]
    common = []
    for choices in zip(*paths):
        if len({id(node) for node in choices}) != 1:
            break
        common.append(choices[0])
    for node in reversed(common):
        for cls in sorted(node.attrs.get('class', '').split()):
            selector = {'tag': node.tag, 'class': cls}
            if sum(_matches(other, selector) for other, _ in walked) == 1:
                return selector
    return None


def _definition(entry, url, scope, selector, recipe):
    query = parse_qs(urlsplit(entry['url']).query, keep_blank_values=True)
    if any(len(values) != 1 or not values[0] for values in query.values()):
        raise ValueError('institution_card_query_namespace_ambiguous')
    config = {'listing_tag': scope['tag'], 'listing_class': scope['class'],
              'record_reader': {**recipe, 'record': selector}}
    if query:
        config['namespace_query'] = {key: values[0] for key, values in query.items()}
    return validate_source({'url': url, 'label': entry['label'], 'adapter': 'html', 'role': 'institution',
        'jurisdiction': entry['jurisdiction'], 'branch': entry['branch'], 'geography': entry['geography'],
        'allowed_hosts': [urlsplit(url).hostname], 'path_prefix': urlsplit(entry['url']).path or '/', 'config': config})


def _document_scope(walked, cards, detail, record, entry):
    tree = _tree(detail)
    other = list(_walk(tree.root))
    source_counts = Counter((node.tag, cls) for node, _ in walked for cls in set(node.attrs.get('class', '').split()))
    other_counts = Counter((node.tag, cls) for node, _ in other for cls in set(node.attrs.get('class', '').split()))
    trails = {id(node): trail for node, trail in walked}
    paths = [(*trails[id(node)], node) for node in cards]
    common = []
    for choices in zip(*paths):
        if len({id(node) for node in choices}) != 1:
            break
        common.append(choices[0])
    title = re.sub(r'[^a-z0-9]+', '', normalized(record['title']))
    issuer = normalized(entry['label'])
    for ancestor in reversed(common):
        classes = sorted(ancestor.attrs.get('class', '').split(), key=lambda value: (-len(value), value))
        for cls in classes:
            key = (ancestor.tag, cls)
            if source_counts[key] != 1 or other_counts[key] != 1:
                continue
            candidate = next(node for node, _ in other if _matches(node, {'tag': key[0], 'class': key[1]}))
            text = normalized(_text(candidate))
            if title not in re.sub(r'[^a-z0-9]+', '', text) or issuer not in text:
                continue
            if any(node.tag == 'a' and '.pdf' in node.attrs.get('href', '').lower() for node, _ in _walk(candidate)):
                return {'tag': key[0], 'class': key[1]}
    return None


def _opening_dates(body, selector):
    from collectors.document_html import DocumentHTML
    from collectors.html_encoding import strict_html
    parser = DocumentHTML(scoped_tag=selector['tag'], scoped_class=selector['class'])
    parser.feed(strict_html(body))
    observations = []
    for context in parser.link_contexts.values():
        match = re.match(r'^(\d{2}/\d{2}/\d{4})\s+edital\s+de\s+abertura\b', normalized(context))
        if not match:
            continue
        try:
            date = datetime.strptime(match[1], '%d/%m/%Y').date().isoformat()
        except ValueError:
            continue
        observations.append({'date': date, 'literal_context': context[:500],
                             'meaning': 'document_list_date_not_verified_original'})
        if len(observations) == 8:
            break
    return observations
