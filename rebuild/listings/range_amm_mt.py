"""Schedule and acquire dated AMM-MT publications for one verified issuer."""

import re
from urllib.parse import parse_qs, urlsplit

from rebuild.core.text import normalized
from rebuild.core.encoding import canonical, digest
from rebuild.listings import daily_store, source_amm_mt
from rebuild.listings.range_content import PUBLICATION
from rebuild.listings.range_http import retain
from rebuild.core.html import node_text, parse_referral_html, resolved_links
from rebuild.listings.scope_policy import applicable


def enroll(connection, scope, first_day, lookback, *, only_url=None, window=None):
    """Enroll the current exact verified route without widening its issuer."""
    from rebuild.listings.source_url_registry import current

    if (not applicable(scope) or not scope.startswith('municipal:')
            or type(lookback) is not int or not 1 <= lookback <= 31):
        raise ValueError('A municipal scope and 1–31 day lookback are required')
    keys = []
    for kind, url, proof in current(connection, scope):
        if (kind != 'diario' or proof.get('verification') != 'amm_mt_entity_and_dated_original'
                or only_url is not None and only_url != url):
            continue
        branch = scope.split(':')[1]
        if url != source_amm_mt.entity_root(proof['entity_id']) or proof['branch'] != branch:
            raise ValueError('AMM-MT registry evidence disagrees with its scope or URL')
        identity = 'amm-mt-' + digest(canonical([scope, url]))[:40]
        target = {'root': {'id': identity, 'kind': 'publication_directory', 'scope': scope, 'branch': branch},
                  'url': url, 'lookback': lookback,
                  'profile': {'adapter': 'portal', 'protocol': 'amm-mt-entity-daily',
                              'entity': {k: proof[k] for k in ('entity_id', 'short', 'label')},
                              'hosts': ['amm.diariomunicipal.org'], 'resume_public_pages': True}}
        keys.append(daily_store.enroll(connection, 'range', identity, target, first_day, window=window, proof=proof))
    return keys


def _next(page, url, identity, stamp):
    links = {target for node, target in resolved_links(page, url)
             if normalized(node_text(node)) == 'proxima pagina'
             and any(p['attrs'].get('id') == 'paginate' for p in node['parents'])}
    if not links:
        return None
    if len(links) != 1:
        raise ValueError('AMM-MT listing has ambiguous continuation')
    target, = links
    parts = urlsplit(target)
    query = parse_qs(parts.query, keep_blank_values=True)
    if (parts._replace(query='').geturl() != source_amm_mt.ROOT or query.get('e') != [identity]
            or query.get('dates') != [stamp] or set(query) - {'e', 'dates', 'sa', 'sb'}
            or len(query.get('sa', ())) != 1 or re.fullmatch(r'[0-9]{1,15},[1-9][0-9]{0,12}', query['sa'][0]) is None
            or query.get('sb', ['']) != ['']):
        raise ValueError('AMM-MT continuation changed its date or issuer')
    return target


def _listed_page(page, issuer, stamp):
    identity, short = source_amm_mt.entity(page, issuer['label'])
    selected = [node['attrs'].get('value') for node in page.nodes if node['tag'] == 'option'
                and 'selected' in node['attrs'] and any(p['attrs'].get('id') == 'id_e' for p in node['parents'])]
    days = [node['attrs'].get('value') for node in page.nodes if node['attrs'].get('id') == 'id_dates']
    if identity != issuer['entity_id'] or short != issuer['short'] or selected != [identity] or days != [stamp]:
        raise ValueError('AMM-MT listing did not confirm its issuer and date')
    rows = list(source_amm_mt.rows(page, issuer['label']))
    advertised = [node for node, _ in resolved_links(page, source_amm_mt.ROOT)
                  if node['attrs'].get('title') == 'Visualizar essa publicação.'
                  and any(p['attrs'].get('id') == 'publications-list' for p in node['parents'])]
    empty = any(normalized(node_text(node)) == 'nao ha mais publicacoes para exibir.'
                and any(p['attrs'].get('id') == 'publications-list' for p in node['parents']) for node in page.nodes)
    if len(advertised) != len(rows) or any(day != stamp for day, _ in rows) or not rows and not empty:
        raise ValueError('AMM-MT dated results could not be verified')
    return rows


def scan(root, day, fetch, profile, deadline):
    """Acquire original act HTML from the issuer's exact daily result pages."""
    issuer = profile['entity']
    if root != source_amm_mt.entity_root(issuer['entity_id']):
        raise ValueError('AMM-MT target differs from its verified issuer')
    fetch(root)
    stamp = day.isoformat()
    url = root + '&dates=' + stamp
    listings, originals = [], {}
    result = {'editions': [], 'publications': [], 'gaps': [], 'original_documents': []}
    for _ in range(6):
        try:
            listing = fetch(url, parent=listings[-1]['url'] if listings else root)
            page = parse_referral_html(listing.raw)
            if listing.url != url or any(url == p['url'] for p in listings):
                raise ValueError('AMM-MT listing URL changed or repeated')
            rows = _listed_page(page, issuer, stamp)
            following = _next(page, url, issuer['entity_id'], stamp)
        except (ValueError, OSError) as error:
            result['gaps'].append({'url': url, 'date': stamp, 'reason': str(error)})
            break
        listings.append({'url': url, 'sha256': retain(fetch.directory, listing.raw)})
        for _, act in rows:
            originals.setdefault(act, url)
        url = following
        if url is None:
            break
    else:
        result['gaps'].append({'url': url, 'date': stamp, 'reason': 'amm_mt_listing_page_limit'})
    result['archive_coverage'] = [{'date': stamp, 'pages': listings, 'next_url': url}]
    for act, parent in originals.items():
        try:
            original = fetch(act, parent=parent)
            text = source_amm_mt.read_original(original, act, stamp, issuer['short'])
        except (ValueError, OSError) as error:
            result['gaps'].append({'url': act, 'date': stamp, 'reason': str(error)})
            continue
        source = {'url': act, 'date': stamp, 'kind': 'html_article',
                  'document_sha256': retain(fetch.directory, original.raw),
                  'text_sha256': retain(fetch.directory, text.encode())}
        result['original_documents'].append(source)
        if any(PUBLICATION.search(normalized(text[start:start+32064])) for start in range(0, len(text), 32000)):
            result['publications'].append(source)
    return result
