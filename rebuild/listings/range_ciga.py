"""Acquire originals for one reviewed CIGA entity and publication day."""

from urllib.parse import parse_qsl, urlencode, urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import canonical, digest
from rebuild.listings import daily_store
from rebuild.listings.range_content import PUBLICATION
from rebuild.listings.range_http import CIGA_SIGNED_PDF_LIMIT, MAX_RESPONSE, _ciga_signed_storage, retain
from rebuild.listings.scout_organizer import _links, _text
from rebuild.listings.scope_policy import applicable
from rebuild.listings.source_ciga import _rows, acquire, ciga_html, entity_root, search_url


def enroll(connection, scope, first_day, lookback, *, only_url=None, window=None):
    """Schedule only scoped CIGA routes proven by the registry verifier."""
    from rebuild.listings.source_url_registry import current

    if (not applicable(scope) or not scope.startswith('municipal:')
            or type(lookback) is not int or not 1 <= lookback <= 31):
        raise ValueError('A municipal scope and 1–31 day lookback are required')
    schedules = []
    for kind, url, proof in current(connection, scope):
        if (kind != 'diario' or proof.get('verification') != 'ciga_entity_and_dated_original'
                or only_url is not None and url != only_url):
            continue
        entity, label = proof['entity_id'], proof['label']
        if url != entity_root(entity) or proof['branch'] != scope.split(':')[1]:
            raise ValueError('CIGA registry evidence disagrees with its scope or URL')
        identity = 'ciga-' + digest(canonical([scope, url]))[:40]
        root = {'id': identity, 'kind': 'publication_directory', 'scope': scope, 'branch': proof['branch']}
        profile = {'adapter': 'portal', 'protocol': 'ciga-entity-daily', 'entity_id': entity, 'entity_label': label,
                   'hosts': ['diariomunicipal.sc.gov.br', 'static.dom.sc.gov.br', 's3cache.dom.sc.gov.br',
                             'edicao.dom.sc.gov.br'],
                   'resume_public_pages': True}
        schedules.append(daily_store.enroll(connection, 'range', identity,
                         {'root': root, 'url': url, 'profile': profile, 'lookback': lookback}, first_day, window=window, proof=proof))
    return schedules


def _issuer_heading(page, root, label):
    expected, issuer = urlsplit(root), normalized(label)
    headings_with_links = {id(parent) for node in page.links for parent in node['parents'] if parent['tag'] == 'h1'}
    for anchor, url in _links(page, root):
        if normalized(_text(anchor)) != issuer or not any(parent['tag'] == 'h1' for parent in anchor['parents']):
            continue
        actual = urlsplit(url)
        if (actual._replace(query='') == expected._replace(query='')
                and sorted(parse_qsl(actual.query)) == sorted(parse_qsl(expected.query))):
            return True
    return any(node['tag'] == 'h1' and id(node) not in headings_with_links and normalized(_text(node)) == issuer
               for node in page.nodes)


def _next_page(listing, query, number):
    expected = urlsplit(query + '&' + urlencode({'AtoASolrDocument_page': number + 1}))
    urls = {url for node, url in _links(ciga_html(listing), listing.url)
            if any(p['tag'] == 'li' and 'next' in p['attrs'].get('class', '').split()
                   and 'disabled' not in p['attrs'].get('class', '').split() for p in node['parents'])}
    for url in urls:
        target = urlsplit(url)
        if (target._replace(query='') != expected._replace(query='')
                or sorted(parse_qsl(target.query)) != sorted(parse_qsl(expected.query))):
            raise ValueError('CIGA continuation changed the verified entity or dates')
    return min(urls) if urls else None


def scan(root, day, fetch, profile, deadline):
    """Read exact date pages, original PDFs and publication leads within the request budget."""
    entity, label = (profile[key] for key in ('entity_id', 'entity_label'))
    if root != entity_root(entity):
        raise ValueError('CIGA root does not match its reviewed issuer')
    fetch(root)
    query = search_url(root, day, day)
    url, parents, listings = query, {}, []
    result = {'editions': [], 'publications': [], 'gaps': [], 'original_documents': []}
    stamp = day.isoformat()
    for number in range(1, 13):
        try:
            listing = fetch(url, parent=listings[-1]['url'] if listings else root)
            if listing.url != url:
                raise ValueError('CIGA dated listing URL changed')
            page = ciga_html(listing)
            if not _issuer_heading(page, root, label):
                raise ValueError('CIGA dated listing did not confirm the issuer')
            rows = list(_rows(listing, label, stamp, stamp))
            empty = any(normalized(_text(node)) == 'nao encontramos nenhum resultado para sua consulta.'
                        for node in page.nodes if node['tag'] == 'strong')
            if not rows and (number != 1 or not empty):
                raise ValueError('CIGA dated listing did not confirm results or an explicit empty day')
            following = _next_page(listing, query, number)
        except (OSError, ValueError) as error:
            result['gaps'].append({'url': url, 'date': stamp, 'reason': str(error)})
            break
        listings.append({'url': url, 'sha256': retain(fetch.directory, listing.raw)})
        for _, act_url in rows:
            parents.setdefault(act_url, url)
        url = following
        if url is None:
            break
    else:
        result['gaps'].append({'url': url, 'date': stamp, 'reason': 'ciga_listing_page_limit'})
    result['archive_coverage'] = [{'date': stamp, 'pages': listings, 'next_url': url}]
    for act_url, parent in parents.items():
        try:
            def request(target, _deadline):
                storage = _ciga_signed_storage(target)
                if storage:
                    # Many acts point into the same signed edition already acquired in this scan.
                    retained = fetch.acquired(storage) or fetch.acquired(target)
                    if retained is not None:
                        return retained
                limit = CIGA_SIGNED_PDF_LIMIT if storage else MAX_RESPONSE
                return fetch(target, parent=parent if target == act_url else fetch.receipts[-1]['url'],
                             limit=limit, timeout=35 if target.endswith('.pdf') else None)
            act, advertised, original, pages, pdf_kind, page = acquire(act_url, deadline, request)
        except (OSError, ValueError) as error:
            result['gaps'].append({'url': act_url, 'date': stamp, 'reason': str(error)})
            continue
        source = {'url': act_url, 'date': stamp, 'kind': 'ciga_original',
                  'pdf_kind': pdf_kind, 'edition_page': page,
                  'original_url': advertised, 'resolved_original_url': original.url,
                  'doc_sha256': retain(fetch.directory, original.raw),
                  'page_text_sha256': retain(fetch.directory, '\f'.join(pages).encode()),
                  'act_sha256': retain(fetch.directory, act.raw)}
        result['original_documents'].append(source)
        for number, text in enumerate(pages, page or 1):
            if PUBLICATION.search(normalized(text)):
                result['publications'].append({**source, 'page': number})
    return result
