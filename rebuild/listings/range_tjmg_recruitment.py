"""Read the current official TJMG recruitment status panels from its court portal."""
from datetime import date
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import dates, normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.institutions.source import digest
from rebuild.listings.range_archive import _in_scope, _nodes, _selector, _url, read_archive_html
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_http import MIB, SourceFailure


CATEGORIES = {
    'staff': ('concursos servidores', 'concurso de servidores'),
    'magistracy': ('concurso magistratura',),
    'extrajudicial': ('concurso extrajudicial',),
}
INDICATORS = {'em andamento': 'listed_ongoing', 'concluidos': 'listed_concluded'}
NOTICE = re.compile(r'\bedital (?:n[º°o.]?\s*)?(\d{1,6})/(\d{4})\b')
LEGACY_GROUP = re.compile(r'\bedit(?:al|ais) dos anos? [12]\d{3}(?:/| (?:e|a) )[12]\d{3}\b')
NOTICE_DATE = re.compile(r'\bdje\s+(\d{1,2})([/.])(\d{1,2})\2(20\d{2})\b')
OPENING = re.compile(r'edital (?:n[º°o.]?\s*)?0*(\d{1,6})/(20\d\d)\s*-\s*dje\s')
DETAIL_ARCHIVE = re.compile(r'/portal-tjmg/(?:concursos-e-selecoes|transparencia/concursos)/[a-z0-9-]+-[0-9A-F]{32}-00[.]htm')
PAGER_ARCHIVE = re.compile(r'/portal-tjmg/(?:concursos-e-selecoes|transparencia/concursos)/lista-de-links'
                           r'(?:/links-pagination/([1-9][0-9]{0,2}))?(?:-[0-9A-F]{32}-00)?[.]htm')
ATTACHMENT = re.compile(r'https://www\.tjmg\.jus\.br/lumis/portal/file/fileDownload\.jsp\?fileId=[0-9A-F]{32}')
ARCHIVE_SECTIONS = {
    'edital e documentos': 'opening', 'editais e documentos': 'opening',
    'portarias e nomeacoes': 'appointments', 'andamento do concurso': 'progress', 'andamentos do concurso': 'progress',
}
ARCHIVE_HEADINGS = {**ARCHIVE_SECTIONS, 'editais e documentos publicados para este concurso': 'opening',
                    'portaria e nomeacoes': 'appointments', 'andamentos': 'progress'}
MAX_DETAILS_PER_CATEGORY = 4
MAX_ARCHIVE_PAGES = 12
MAX_DJE_COPIES = 4
DJE_HEADER = re.compile(
    r'^diario do judiciario eletronico/tjmg [a-z0-9ªô /-]{1,40} '
    r'disponibilizacao: (\d{1,2} de [a-z]+ de 20\d\d) publicacao: (\d{1,2} de [a-z]+ de 20\d\d)\b'
)


def _caption(node):
    return ' '.join(' '.join(node['text']).split())


def _linked_page(response, captions, fetch):
    home = read_archive_html(response)
    host = urlsplit(response.url).hostname
    links = {canonical_url(node['attrs']['href'], response.url) for node in home.links
             if normalized(_caption(node)) in captions}
    qualified = {url for url in links if urlsplit(url).hostname == host and _in_scope(url, f'https://{host}/portal-tjmg/')
                 and not urlsplit(url).query}
    if len(qualified) != 1 or links != qualified:
        raise SourceFailure('tjmg_recruitment_navigation_unverified')
    url = links.pop()
    found = fetch(url, parent=response.url)
    if found.url != url or found.status != 200:
        raise SourceFailure('tjmg_recruitment_page_response_unverified')
    return found


def _panel_links(reader, panel, base, status):
    scope = f'https://{urlsplit(base).hostname}/portal-tjmg/concursos-e-selecoes/'
    records = {}
    for node in reader.links:
        if not any(parent is panel for parent in node['parents']):
            continue
        title = _caption(node).removeprefix('arrow_forward ').removeprefix('arrow_forward')
        found = NOTICE.search(normalized(title))
        url = canonical_url(node['attrs']['href'], base)
        if (not _in_scope(url, scope) or urlsplit(url).query or not url.endswith('.htm')
                or 'link-detail' not in node['attrs'].get('class', '').split()
                or url in records):
            raise SourceFailure('tjmg_recruitment_panel_record_unverified')
        if found:
            record = {'title': title, 'url': url, 'identifier': f'{int(found[1])}/{found[2]}'}
        elif status == 'listed_concluded' and LEGACY_GROUP.search(normalized(title)):
            record = {'title': title, 'url': url, 'kind': 'legacy_archive_group'}
        else:
            raise SourceFailure('tjmg_recruitment_panel_record_unverified')
        if re.search(r'\b(?:anulad[oa]s?|suspens[oa]s?|cancelad[oa]s?|revogad[oa]s?)\b', normalized(title)):
            record['scope_flag'] = 'caption_requires_status_review'
        records[url] = record
    if not 1 <= len(records) <= 100:
        raise SourceFailure('tjmg_recruitment_panel_empty_or_unbounded')
    return records


def recruitment_panels(response):
    """Bind current portal status labels to the exact official editais they contain."""
    reader = read_archive_html(response)
    panels = {}
    for heading in reader.nodes:
        attrs = heading['attrs']
        if attrs.get('role') != 'tab' or 'collapsible-header' not in attrs.get('class', '').split():
            continue
        label = normalized(_caption(heading)).removesuffix(' expand_more')
        status = INDICATORS.get(label)
        if status is None:
            continue
        controls = attrs.get('aria-controls')
        matches = [node for node in reader.nodes if node['attrs'].get('role') == 'tabpanel'
                   and node['attrs'].get('id') == controls and controls is not None
                   and node['attrs'].get('aria-labelledby') == attrs.get('id')]
        if len(matches) != 1 or status in panels:
            raise SourceFailure('tjmg_recruitment_panel_controls_unverified')
        panels[status] = _panel_links(reader, matches[0], response.url, status)
    if set(panels) != set(INDICATORS.values()) or panels['listed_ongoing'].keys() & panels['listed_concluded'].keys():
        raise SourceFailure('tjmg_recruitment_panel_status_unverified')
    return {key: list(values.values()) for key, values in panels.items()}


def _nodes_under(reader, selector, parent=None):
    return _nodes(reader, _selector(selector), parent)


def _only(nodes, reason):
    if len(nodes) != 1:
        raise SourceFailure(reason)
    return nodes[0]


def _detail_panels(response, record):
    reader = read_archive_html(response)
    main = _only(_nodes_under(reader, 'main#go-to-main'), 'tjmg_recruitment_detail_unverified')
    article = _only(_nodes_under(reader, 'article.article-detail', main), 'tjmg_recruitment_detail_unverified')
    header = _only(_nodes_under(reader, 'div.article-header', article), 'tjmg_recruitment_detail_unverified')
    title = _only(_nodes_under(reader, 'h1', header), 'tjmg_recruitment_detail_unverified')
    status = _only(_nodes_under(reader, 'h3', header), 'tjmg_recruitment_detail_unverified')
    if (_caption(title) != record['title'] or normalized(_caption(status)) != 'situacao - em andamento'):
        raise SourceFailure('tjmg_recruitment_detail_scope_conflict')
    found = {}
    # The portal closes the title article before rendering its archive panels elsewhere in main.
    for heading in _nodes_under(reader, 'div.collapsible-header[role=tab]', main):
        role = ARCHIVE_SECTIONS.get(normalized(_caption(heading)).removesuffix(' expand_more'))
        if role is None:
            continue
        attrs = heading['attrs']
        panels = [node for node in _nodes_under(reader, 'div[role=tabpanel]', main)
                  if node['attrs'].get('id') == attrs.get('aria-controls') and attrs.get('aria-controls')
                  and node['attrs'].get('aria-labelledby') == attrs.get('id')]
        if role in found:
            raise SourceFailure('tjmg_recruitment_detail_panel_conflict')
        found[role] = _only(panels, 'tjmg_recruitment_detail_panel_unverified')
    if 'opening' not in found:
        raise SourceFailure('tjmg_recruitment_detail_opening_panel_missing')
    return reader, found


def _archive_response(fetch, reader, panel, response):
    links = {_url(node, response.url) for node in _nodes_under(reader, 'a.link-detail[href]', panel)}
    if not links:
        return None
    target = _only(list(links), 'tjmg_recruitment_detail_archive_unverified')
    parsed = urlsplit(target)
    if parsed.hostname != urlsplit(response.url).hostname or parsed.query or not DETAIL_ARCHIVE.fullmatch(parsed.path):
        raise SourceFailure('tjmg_recruitment_detail_archive_unverified')
    archive = fetch(target, parent=response.url)
    if archive.url != target or archive.status != 200:
        raise SourceFailure('tjmg_recruitment_detail_archive_response_unverified')
    return archive


def _archive_listing(response, contest, section):
    reader = read_archive_html(response)
    view = _only(_nodes_under(reader, 'div.br-jus-tjmg-portal-service-concursos-linkListAll'),
                 'tjmg_recruitment_document_archive_unverified')
    intro = _only(_nodes_under(reader, 'section.intro', view), 'tjmg_recruitment_archive_scope_unverified')
    heading = _only(_nodes_under(reader, 'h1.heading', intro), 'tjmg_recruitment_archive_scope_unverified')
    backlink = _only(_nodes_under(reader, 'a[href]', intro), 'tjmg_recruitment_archive_scope_unverified')
    if ARCHIVE_HEADINGS.get(normalized(_caption(heading))) != section or _url(backlink, response.url) != contest:
        raise SourceFailure('tjmg_recruitment_archive_scope_unverified')
    body = _only(_nodes_under(reader, 'ul#relatedContentList', view), 'tjmg_recruitment_document_archive_unverified')
    return reader, view, body


def _pagination_target(link, url, page):
    target = _url(link, url)
    route = urlsplit(target)
    match = PAGER_ARCHIVE.fullmatch(route.path)
    if (route.hostname != urlsplit(url).hostname or route.query or match is None
            or (int(match[1]) if match[1] else 1) != page):
        raise SourceFailure('tjmg_recruitment_archive_pagination_unverified')
    return target


def _page_links(reader, view, url, page):
    pagers = _nodes_under(reader, 'ul.pagination', view)
    if not pagers and page == 1:
        return {}, None
    pager = _only(pagers, 'tjmg_recruitment_archive_pagination_unverified')
    numbered, active, next_links = {}, [], []
    for item in _nodes_under(reader, 'li', pager):
        link = _only(_nodes_under(reader, 'a', item), 'tjmg_recruitment_archive_pagination_unverified')
        if 'href' in link['ambiguous_attrs']:
            raise SourceFailure('tjmg_recruitment_archive_pagination_unverified')
        caption = _caption(link)
        if caption == 'chevron_right':
            next_links.append(_pagination_target(link, url, page + 1) if link['attrs'].get('href') else None)
            continue
        if caption == 'chevron_left':
            continue
        if not re.fullmatch(r'[1-9][0-9]{0,2}', caption) or int(caption) in numbered:
            raise SourceFailure('tjmg_recruitment_archive_pagination_unverified')
        number = int(caption)
        numbered[number] = _pagination_target(link, url, number)
        if 'active' in item['attrs'].get('class', '').split():
            active.append(number)
    following = numbered.get(page + 1)
    # The publisher uses the disabled class on its chevrons even when their links work.
    if (active != [page] or page > 1 and numbered[page] != url or next_links != [following]
            or any(number > page for number in numbered) and following is None):
        raise SourceFailure('tjmg_recruitment_archive_pagination_unverified')
    return numbered, following


def _archive_pages(fetch, response, contest, section):
    known, seen_lists = {}, set()
    for page in range(1, MAX_ARCHIVE_PAGES + 1):
        reader, view, body = _archive_listing(response, contest, section)
        links = tuple(sorted((_caption(node), node['attrs']['href']) for node in _nodes_under(reader, 'a[href]', body)))
        if not links or links in seen_lists:
            raise SourceFailure('tjmg_recruitment_archive_document_list_unverified')
        seen_lists.add(links)
        try:
            numbered, following = _page_links(reader, view, response.url, page)
        except (ValueError, OSError):
            if page == 1:
                yield response, reader, body
            raise
        if any(numbered[number] != known[number] for number in numbered.keys() & known.keys()):
            raise SourceFailure('tjmg_recruitment_archive_pagination_unverified')
        known.update(numbered)
        yield response, reader, body
        if following is None:
            if any(number > page for number in known):
                raise SourceFailure('tjmg_recruitment_archive_pagination_unverified')
            return
        if page == MAX_ARCHIVE_PAGES:
            raise SourceFailure('tjmg_recruitment_archive_page_budget')
        response = fetch(following, parent=response.url, timeout=8)
        if response.status != 200 or response.url != following:
            raise SourceFailure('tjmg_recruitment_archive_pagination_response_unverified')


def _documents(reader, panel, url, record, window, *, section):
    for node in _nodes_under(reader, 'a[title]', panel):
        title = node['attrs']['title']
        if not 0 < len(title) <= 500:
            continue
        caption = normalized(title)
        stamps = NOTICE_DATE.findall(caption)
        if not stamps:
            continue
        day, _, month, year = stamps[0]
        try:
            stamp = date(int(year), int(month), int(day))
        except ValueError:
            continue
        match = OPENING.match(caption)
        opening = (section == 'opening' and match is not None
                   and f'{int(match[1])}/{match[2]}' == record['identifier'])
        if stamp > window[1] or len(stamps) != 1 or not (opening or window[0] <= stamp):
            continue
        target = _url(node, url)
        static_pdf = (target.lower().endswith('.pdf') and not urlsplit(target).query
                      and (_in_scope(target, 'https://www.tjmg.jus.br/data/files')
                           or _in_scope(target, 'https://www8.tjmg.jus.br/institucional/at/pdf')))
        if not static_pdf and not ATTACHMENT.fullmatch(target):
            continue
        yield {'kind': 'institution_archive_lead', 'date': stamp.isoformat(), 'title': title,
               'url': target, 'listing_url': url, 'date_origin': 'tjmg_dje_caption',
               'contest_identifier': record['identifier'], 'opening': opening}


def _recruitment_documents(fetch, response, record, window, result):
    detail = fetch(record['url'], parent=response.url)
    if detail.url != record['url'] or detail.status != 200:
        raise SourceFailure('tjmg_recruitment_detail_response_unverified')
    reader, panels = _detail_panels(detail, record)
    coverage = {'kind': 'tjmg_recruitment_documents', 'status': 'observed', 'url': detail.url,
                'listing_urls': [detail.url], 'identifier': record['identifier'], 'opening_sources': [],
                'pages': [{'url': detail.url, 'sha256': digest(detail.raw)}]}
    result['archive_coverage'].append(coverage)
    documents = {}
    for section, panel in panels.items():
        for lead in _documents(reader, panel, detail.url, record, window, section=section):
            documents[lead['url']] = lead
        archive = None
        try:
            archive = _archive_response(fetch, reader, panel, detail)
            if archive is None:
                continue
            for page, listing, body in _archive_pages(fetch, archive, detail.url, section):
                coverage['listing_urls'].append(page.url)
                coverage['pages'].append({'url': page.url, 'sha256': digest(page.raw)})
                for lead in _documents(listing, body, page.url, record, window, section=section):
                    documents.setdefault(lead['url'], lead)
        except (ValueError, OSError) as error:
            coverage['status'] = 'partial'
            result['gaps'].append({'reason': str(error)[:240], 'url': archive.url if archive else detail.url,
                                   'kind': 'tjmg_recruitment_documents',
                                   'section': section})
    for lead in documents.values():
        if lead['opening']:
            coverage['opening_sources'].append(lead)
        if window[0].isoformat() <= lead['date']:
            result['publications'].append(lead)
    if len(coverage['opening_sources']) != 1:
        coverage['status'] = 'partial'
        result['gaps'].append({'reason': 'tjmg_recruitment_original_opening_unverified',
                               'url': detail.url, 'kind': 'tjmg_recruitment_documents'})


def scan_tjmg_recruitment(home, fetch, result, window):
    """Retain independent recruitment status evidence and scoped coverage gaps."""
    index = _linked_page(home, ('concursos e selecoes',), fetch)
    for category, captions in CATEGORIES.items():
        try:
            response = _linked_page(index, captions, fetch)
            rows = recruitment_panels(response)
        except (ValueError, OSError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'url': index.url, 'kind': 'tjmg_recruitment_index',
                                   'category': category})
            continue
        result['archive_coverage'].append({'kind': 'tjmg_recruitment_status_index', 'status': 'observed',
                                           'category': category, 'url': response.url, 'listing_urls': [response.url],
                                           'sha256': digest(response.raw), 'basis': 'current_portal_panel', 'panels': rows})
        ongoing = sorted(rows['listed_ongoing'], key=lambda item: int(item['identifier'].split('/')[1]), reverse=True)
        if len(ongoing) > MAX_DETAILS_PER_CATEGORY:
            result['gaps'].append({'reason': 'tjmg_recruitment_detail_budget', 'url': response.url,
                                   'category': category, 'unvisited': len(ongoing) - MAX_DETAILS_PER_CATEGORY})
        for record in ongoing[:MAX_DETAILS_PER_CATEGORY]:
            try:
                _recruitment_documents(fetch, response, record, window, result)
            except (ValueError, OSError) as error:
                result['gaps'].append({'reason': str(error)[:240], 'url': record['url'],
                                       'kind': 'tjmg_recruitment_documents', 'category': category})


def _dje_copy_dates(pages, lead):
    header = DJE_HEADER.match(normalized(pages[0][:500]))
    if header is None:
        raise SourceFailure('tjmg_recruitment_dje_copy_header_unverified')
    available, = dates(header[1])
    published, = dates(header[2])
    identities = {f'{int(number)}/{year}' for page in pages[:3] for number, year in NOTICE.findall(normalized(page))}
    if available != lead['date'] or published < available or lead['contest_identifier'] not in identities:
        raise SourceFailure('tjmg_recruitment_dje_copy_scope_unverified')
    return {'available_on': available, 'published_on': published}


def check_tjmg_gazette_documents(fetch, result):
    """Separate the printed availability and publication dates on public recruitment DJe copies."""
    leads = [row for row in result['publications'] if row.get('date_origin') == 'tjmg_dje_caption']
    for lead in leads[:MAX_DJE_COPIES]:
        try:
            response = fetch(lead['url'], parent=lead['listing_url'], limit=6 * MIB, timeout=20)
            if (response.url != lead['url'] or response.status != 200
                    or response.headers.get('content-type', '').partition(';')[0] != 'application/pdf'):
                raise SourceFailure('tjmg_recruitment_dje_copy_response_unverified')
            proof = _dje_copy_dates(_pdf_text(response.raw, fetch.deadline), lead)
        except (ValueError, OSError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'url': lead['url'], 'kind': 'tjmg_recruitment_dje_copy'})
            continue
        lead.update(proof, date_origin='tjmg_dje_availability', document_sha256=digest(response.raw))
    if len(leads) > MAX_DJE_COPIES:
        result['gaps'].append({'reason': 'tjmg_recruitment_dje_copy_budget', 'url': leads[0]['listing_url'],
                               'unvisited': len(leads) - MAX_DJE_COPIES})
