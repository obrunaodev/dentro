"""Find actual publication days from the issuer's yearly index of signed acts."""

from datetime import datetime
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.institutions.source import digest
from rebuild.listings.authorization_leads import authorization_clause, authorization_kind
from rebuild.listings.daily_dou_article import MAX_ARTICLE, _Article, _validate_link
from rebuild.listings.range_archive import _in_scope, read_archive_html
from rebuild.listings.range_dou import HTML_ACCEPT, SLUG


def _label(node):
    return ' '.join(' '.join(node['text']).split())


def _page(response):
    if response.status != 200:
        raise ValueError('The legislative index did not return a successful page')
    return read_archive_html(response)


def _child(response, caption):
    links = {canonical_url(node['attrs']['href'], response.url) for node in _page(response).links
             if normalized(_label(node)) == normalized(caption) and 'href' not in node['ambiguous_attrs']
             and any(parent['attrs'].get('id') == 'content-core' for parent in node['parents'])}
    scoped = [url for url in links if _in_scope(url, response.url) and url != response.url]
    if len(scoped) != 1:
        raise ValueError('Annual legislation index lacks one linked child for ' + caption)
    return scoped[0]


def _candidates(response):
    reader = _page(response)
    containers = [n for n in reader.nodes if n['attrs'].get('id') == 'parent-fieldname-text']
    if len(containers) != 1:
        raise ValueError('Missing unique official acts list')
    rows = [n for n in reader.nodes if n['tag'] == 'p' and any(p is containers[0] for p in n['parents'])]
    links = {}
    for node in reader.links:
        parent = next((p for p in reversed(node['parents']) if p['tag'] == 'p'), None)
        if parent is not None:
            links.setdefault(id(parent), []).append(node)
    candidates, gaps = {}, []
    for i,row in enumerate(rows):
        kind = authorization_kind(_label(row))
        if not kind:
            continue
        heading = links.get(id(rows[i-1]), []) if i else []
        if len(heading) != 1 or 'href' in heading[0]['ambiguous_attrs']:
            gaps.append({'reason':'authorization_index_heading_ambiguous', 'url':response.url})
            continue
        url = canonical_url(heading[0]['attrs']['href'], response.url)
        parts = urlsplit(url)
        prefix = '/web/dou/-/'
        if (parts.netloc != 'www.in.gov.br' or not parts.path.startswith(prefix)
                or not SLUG.fullmatch(parts.path[len(prefix):]) or parts.query or parts.fragment):
            gaps.append({'reason':'authorization_index_original_source_unqualified', 'url':response.url})
            continue
        key = _label(heading[0]), kind
        candidates.setdefault(url,set()).add(key)
    return candidates, gaps


def _original(response, label, kind):
    fields, body, certified = _Article(response.raw).read()
    stamp, edition, section, page, _ = fields
    signed = authorization_clause(body)
    if normalized(body.splitlines()[0]) != normalized(label) or signed is None or signed[0] != kind:
        raise ValueError('The original act differs from the indexed authorization')
    _validate_link(certified, stamp, page, section)
    return {'date':datetime.strptime(stamp,'%d/%m/%Y').date().isoformat(), 'edition':edition,
            'section':section, 'url':response.url, 'sha256':digest(response.raw),
            'document_digest':digest(' '.join(body.split()).encode())}


def scan_index(root, window, fetch, profile):
    """Visit dated authority indexes and return independently verifiable DOU follow-up dates."""
    first = fetch(root)
    result = {'publications':[], 'editions':[], 'gaps':[], 'archive_coverage':[], 'gazette_rechecks':[]}
    years = {day.year for day in window}
    for year in sorted(years):
        annual = fetch(_child(first,str(year)),parent=first.url)
        index = fetch(_child(annual,profile['index_caption']),parent=annual.url)
        candidates, gaps = _candidates(index)
        result['gaps'].extend(gaps)
        for url, versions in candidates.items():
            try:
                if len(versions) != 1:
                    raise ValueError('Conflicting labels in the annual official index')
                article = fetch(url,parent=index.url,limit=MAX_ARTICLE,headers={'Accept':HTML_ACCEPT})
                if article.url != url or article.status != 200:
                    raise ValueError('Official index article did not resolve directly')
                entry = _original(article,*next(iter(versions)))
                if entry['date'] <= window[1].isoformat():
                    result['gazette_rechecks'].append(entry)
            except (OSError,ValueError) as error:
                result['gaps'].append({'reason':str(error)[:240],'url':url,'stage':'authorization_index'})
        result['archive_coverage'].append({'scope':'published authorization headings in the annual official index',
            'url':index.url,'sha256':digest(index.raw),'linked_candidates':len(candidates),'year':year})
    return result
