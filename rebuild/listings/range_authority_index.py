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


def _article_address(raw):
    parsed = urlsplit(raw)
    if (parsed.scheme != 'https' or parsed.netloc != 'www.in.gov.br' or parsed.query or parsed.fragment
            or canonical_url(raw) != raw):
        raise ValueError('authorization_index_original_source_unqualified')
    for prefix in ('/web/dou/-/', '/en/web/dou/-/'):
        if parsed.path.startswith(prefix):
            slug = parsed.path[len(prefix):]
            match = SLUG.fullmatch(slug)
            if match and not slug.startswith('/') and '//' not in slug:
                return match[1], 'https://www.in.gov.br/web/dou/-/' + slug
    raise ValueError('authorization_index_original_source_unqualified')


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
        url = heading[0]['attrs']['href']
        try:
            identifier, canonical = _article_address(url)
        except ValueError:
            gaps.append({'reason':'authorization_index_original_source_unqualified', 'url':response.url})
            continue
        candidates.setdefault(identifier, set()).add((canonical, _label(heading[0]), kind, url))
    return candidates, gaps


def _original(response, label, kind):
    fields, body, certified = _Article(response.raw).read()
    stamp, edition, section, page, issuer = fields
    signed = authorization_clause(body)
    if normalized(body.splitlines()[0]) != normalized(label) or signed is None or signed[0] != kind:
        raise ValueError('The original act differs from the indexed authorization')
    journal = _validate_link(certified, stamp, page, section)
    return {'date':datetime.strptime(stamp,'%d/%m/%Y').date().isoformat(), 'edition':edition,
            'section':section, 'page':page, 'issuer':issuer, 'journal':journal,
            'url':response.url, 'sha256':digest(response.raw),
            'document_digest':digest(' '.join(body.split()).encode())}


def _indexed_original(versions, parents, fetch):
    identities = {(url, label, kind) for url, label, kind, _ in versions}
    if len(identities) != 1:
        raise ValueError('Conflicting originals in the annual official index')
    canonical, label, kind = identities.pop()
    aliases = sorted({linked for _, _, _, linked in versions if linked != canonical})
    captures = []
    parent = None
    for url in [*aliases, canonical]:
        article = fetch(url, parent=parents.get(url, parent), limit=MAX_ARTICLE, headers={'Accept':HTML_ACCEPT})
        if article.url != url or article.status != 200:
            raise ValueError('Official index article did not resolve directly')
        captures.append(_original(article, label, kind))
        parent = url
    entry = captures.pop()
    for localized in captures:
        if any(localized[key] != entry[key] for key in ('document_digest','date','edition','section','page','issuer','journal')):
            raise ValueError('Localized DOU original differs from its canonical publication')
    if captures:
        entry['indexed_originals'] = [{'url':row['url'], 'sha256':row['sha256']} for row in captures]
    return entry


def scan_index(root, window, fetch, profile):
    """Visit dated authority indexes and return independently verifiable DOU follow-up dates."""
    first = fetch(root)
    result = {'publications':[], 'editions':[], 'gaps':[], 'archive_coverage':[], 'gazette_rechecks':[]}
    years = {day.year for day in window}
    candidates = {}
    for year in sorted(years):
        try:
            annual = fetch(_child(first,str(year)),parent=first.url)
            index = fetch(_child(annual,profile['index_caption']),parent=annual.url)
            indexed, gaps = _candidates(index)
        except (OSError, ValueError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'url': root, 'year': year,
                                   'stage': 'authorization_index'})
            continue
        result['gaps'].extend(gaps)
        for identity, versions in indexed.items():
            candidates.setdefault(identity, []).append((index.url, versions))
        result['archive_coverage'].append({'scope':'published authorization headings in the annual official index',
            'url':index.url,'sha256':digest(index.raw),'linked_candidates':len(indexed),'year':year})
    for occurrences in candidates.values():
        parents = {}
        versions = set()
        for index_url, indexed_versions in occurrences:
            versions.update(indexed_versions)
            for _, _, _, url in indexed_versions:
                parents.setdefault(url, index_url)
        try:
            entry = _indexed_original(versions, parents, fetch)
            if entry['date'] <= window[1].isoformat():
                result['gazette_rechecks'].append(entry)
        except (OSError, ValueError) as error:
            result['gaps'].append({'reason':str(error)[:240],'url':min(row[3] for row in versions),
                                   'stage':'authorization_index'})
    return result
