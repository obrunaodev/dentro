"""Acquire originals for one reviewed CIGA entity and publication day."""

from collections import Counter
import re
from urllib.parse import parse_qsl, urlencode, urlsplit

from rebuild.core.text import normalized
from rebuild.core.encoding import canonical, digest
from rebuild.listings import daily_store
from rebuild.listings.range_content import PUBLICATION
from rebuild.listings.publisher_rules import CIGA_SIGNED_PDF_LIMIT, ciga_signed_storage
from rebuild.transport.http import MAX_RESPONSE
from rebuild.transport.bodies import retain
from rebuild.core.html import node_text, resolved_links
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
    for anchor, url in resolved_links(page, root):
        if normalized(node_text(anchor)) != issuer or not any(parent['tag'] == 'h1' for parent in anchor['parents']):
            continue
        actual = urlsplit(url)
        if (actual._replace(query='') == expected._replace(query='')
                and sorted(parse_qsl(actual.query)) == sorted(parse_qsl(expected.query))):
            return True
    return any(node['tag'] == 'h1' and id(node) not in headings_with_links and normalized(node_text(node)) == issuer
               for node in page.nodes)


def _next_page(listing, query, number):
    expected = urlsplit(query + '&' + urlencode({'AtoASolrDocument_page': number + 1}))
    urls = {url for node, url in resolved_links(ciga_html(listing), listing.url)
            if any(p['tag'] == 'li' and 'next' in p['attrs'].get('class', '').split()
                   and 'disabled' not in p['attrs'].get('class', '').split() for p in node['parents'])}
    for url in urls:
        target = urlsplit(url)
        if (target._replace(query='') != expected._replace(query='')
                or sorted(parse_qsl(target.query)) != sorted(parse_qsl(expected.query))):
            raise ValueError('CIGA continuation changed the verified entity or dates')
    return min(urls) if urls else None


def _declared_total(page, label, start, end):
    stamp = start.strftime('%d/%m/%Y')
    dates = ['data: ' + stamp] if start == end else ['a partir de: ' + stamp, 'ate: ' + end.strftime('%d/%m/%Y')]
    filters = [normalized(node_text(node)) for node in page.nodes if node['tag'] == 'li'
               and any(parent['attrs'].get('id') == 'listaConsulta' for parent in node['parents'])]
    if Counter(filters) != Counter(['entidade: ' + normalized(label), 'contendo os termos: *:*', *dates]):
        raise ValueError('Official query did not echo the exact issuer, dates and unfiltered search')
    totals = []
    for node in page.nodes:
        if node['tag'] == 'p' and 'quiet' in node['attrs'].get('class', '').split():
            count = re.fullmatch(r'fo(?:i encontrada|ram encontradas) ([0-9]{1,8}) publica(?:cao|coes) '
                                 r'para a seguinte pesquisa:', normalized(node_text(node)))
            if count:
                totals.append(int(count[1]))
    return totals[0] if len(totals) == 1 and totals[0] <= 1200 else None


def _listing_evidence(response, root, label, start, end):
    page = ciga_html(response)
    if response.status != 200 or not _issuer_heading(page, root, label):
        raise ValueError('Publisher did not confirm the specific issuer')
    total = _declared_total(page, label, start, end)
    headings = [url for node, url in resolved_links(page, response.url) if any(p['tag'] == 'h4' for p in node['parents'])]
    rows = list(_rows(response, label, start.isoformat(), end.isoformat()))
    empty = any(node['tag'] == 'strong' and normalized(node_text(node)) == 'nao encontramos nenhum resultado para sua consulta.'
                for node in page.nodes)
    if total is None:
        reason = 'Official search total missing, ambiguous or above budget'
    elif Counter(url for _, url in rows) != Counter(headings) or len(set(headings)) != len(headings):
        reason = 'Unidentified, out-of-range, duplicate or wrong-issuer original row'
    elif (total == 0) != empty or (total > 0) != bool(rows):
        reason = 'Publisher total, rows and no-results message disagree'
    else:
        reason = None
    return total, rows, reason


def verified_rows(response, root, label, start, end):
    """Require a fully reconciled result page before a window can establish empty dates."""
    total, rows, reason = _listing_evidence(response, root, label, start, end)
    if reason:
        raise ValueError(reason)
    return total, rows


def _daily_listing(root, day, fetch, label, gaps):
    query = search_url(root, day, day)
    url, parents, listings = query, {}, []
    stamp = day.isoformat()
    total = None
    for number in range(1, 13):
        try:
            listing = fetch(url, parent=listings[-1]['url'] if listings else root)
            if listing.url != url:
                raise ValueError('CIGA dated listing URL changed')
            expected, rows, reason = _listing_evidence(listing, root, label, day, day)
            if (total is not None and expected != total) or any(link in parents for _, link in rows):
                reason = 'Publisher total changed or result duplicated across pages'
            total = expected
            listings.append({'url': url, 'sha256': retain(fetch.directory, listing.raw)})
            # A defective row invalidates a coverage claim, while each exact issuer/date row can still lead to an original.
            for _, link in rows:
                parents.setdefault(link, url)
            if reason:
                gaps.append({'url': url, 'date': stamp, 'reason': reason})
            following = _next_page(listing, query, number)
            if following is None and len(parents) != total:
                raise ValueError('Pagination ended before every official result was accounted for')
            if following and total is not None and len(parents) >= total:
                gaps.append({'url': url, 'date': stamp, 'reason': 'Continuation exceeds official total'})
        except (OSError, ValueError) as error:
            gaps.append({'url': url, 'date': stamp, 'reason': str(error)})
            break
        url = following
        if url is None:
            break
    else:
        gaps.append({'url': url, 'date': stamp, 'reason': 'ciga_listing_page_limit'})
    return parents, {'date': stamp, 'pages': listings, 'next_url': url or (gaps[0]['url'] if gaps else None)}


def scan(root, day, fetch, profile, deadline):
    """Read exact date pages, original PDFs and publication leads within the request budget."""
    entity, label = (profile[key] for key in ('entity_id', 'entity_label'))
    if root != entity_root(entity):
        raise ValueError('CIGA root does not match its reviewed issuer')
    landing = fetch(root)
    if landing.url != root or landing.status != 200:
        raise ValueError('Official entity landing page unavailable')
    result = {'editions': [], 'publications': [], 'gaps': [], 'original_documents': []}
    stamp = day.isoformat()
    parents, coverage = _daily_listing(root, day, fetch, label, result['gaps'])
    result['archive_coverage'] = [coverage]
    for act_url, parent in parents.items():
        try:
            def request(target, _deadline):
                storage = ciga_signed_storage(target)
                if storage:
                    # Many acts point into the same signed edition already acquired in this scan.
                    retained = fetch.acquired(storage) or fetch.acquired(target)
                    if retained is not None:
                        return retained
                limit = CIGA_SIGNED_PDF_LIMIT if storage else MAX_RESPONSE
                return fetch(target, parent=parent if target == act_url else fetch.receipts[-1]['url'],
                             limit=limit, timeout=35 if target.endswith('.pdf') else None)
            act, advertised, original, pages, pdf_kind, page = acquire(act_url, deadline, request)
            if page and any(r['url'] == original.url and r.get('revalidation') for r in fetch.receipts):
                from rebuild.listings.archive_signed_edition import verify_page

                verify_page(act_url, advertised, page, pages)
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
