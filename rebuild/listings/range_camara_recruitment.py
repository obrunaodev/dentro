"""Read Câmara-owned recruitment catalogs and verify signed-date lead documents."""
from datetime import date
import re
from urllib.parse import unquote, urlsplit

from rebuild.blind.handoff_html import dates, normalized
from rebuild.institutions.source import digest
from rebuild.listings.range_archive import _nodes, _selector, _url, read_archive_html
from rebuild.listings.range_calendars import _caption, _one
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_http import MIB, SourceFailure


CHAMBER = 'https://www.camara.leg.br'
PORTAL = 'https://www2.camara.leg.br'
ROOTS = (('Transparência', CHAMBER + '/transparencia/'), ('Recursos Humanos', CHAMBER + '/transparencia/recursos-humanos'),
         ('Concursos', PORTAL + '/transparencia/recursos-humanos/concursos'),
         ('Editais', PORTAL + '/transparencia/recursos-humanos/concursos/editais'))
SCOPE = PORTAL + '/transparencia/recursos-humanos/concursos'
NOTICE = re.compile(r'^edital (cd(?:/[a-z]{2,6})?) (\d{1,6})/(20\d\d)\b')
SIGNED = re.compile(r'\bedital n[º°o.]? (\d{1,6})\s*[-–—]\s*(cd(?:/[a-z]{2,6})?),? de (\d{1,2} de [a-z]+ de 20\d\d)\b')
MONTHS = 'janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro'.split()


def _navigate_docs(home, fetch):
    page = home
    for caption, target in ROOTS:
        reader = read_archive_html(page)
        matches = {_url(node, page.url) for node in reader.links if normalized(_caption(node)) == normalized(caption)}
        if target not in matches:
            raise SourceFailure('camara_recruitment_navigation_unverified')
        page = fetch(target, parent=page.url)
        if page.url != target:
            raise SourceFailure('camara_recruitment_page_redirected')
    return page


def _catalog(response, window):
    reader = read_archive_html(response)
    content = _one(reader, 'div#content-core')
    sections = _nodes(reader, _selector('div.year-section'), content)
    cohorts, records = set(), {}
    for section in sections:
        title = _caption(_one(reader, 'h4.year-title', section))
        years = {int(year) for year in re.findall(r'\b20\d\d\b', title)}
        if not years or max(years) < window[0].year or min(years) > window[1].year:
            continue
        cohort = None
        for node in reader.nodes:
            if not any(owner is section for owner in node['parents']):
                continue
            if node['tag'] == 'h5' and _caption(node):
                cohort = _caption(node)
                cohorts.add(cohort)
            if node['tag'] != 'a' or not (match := NOTICE.match(normalized(_caption(node)))):
                continue
            url = _url(node, response.url)
            if (not url.startswith(SCOPE + '/arquivos-') or urlsplit(url).query or url in records or not cohort):
                raise SourceFailure('camara_recruitment_catalog_link_unverified')
            records[url] = {'url': url, 'title': _caption(node)[:500], 'serial': str(int(match[2])), 'year': int(match[3]),
                            'issuer_code': match[1], 'cohort': cohort}
    if not 1 <= len(records) <= 240 or not cohorts:
        raise SourceFailure('camara_recruitment_catalog_scope_unverified')
    return tuple(sorted(cohorts)), list(records.values())


def _path_date(url):
    suffix = normalized(unquote(urlsplit(url).path.rsplit('/', 1)[-1]))
    parts = re.search(r'(\d{1,2})-de-([a-z]+)-de-(20\d\d)(?:[.]pdf)?$', suffix)
    if parts and parts[2] in MONTHS:
        return date(int(parts[3]), MONTHS.index(parts[2]) + 1, int(parts[1]))
    return None


def _original(record, listing, expected, fetch):
    response = fetch(record['url'], parent=listing.url, limit=3 * MIB)
    if response.url != record['url'] or response.headers.get('content-type', '').partition(';')[0].lower() != 'application/pdf':
        raise SourceFailure('camara_recruitment_original_pdf_unqualified')
    pages = _pdf_text(response.raw, fetch.deadline)
    _require_signed_heading(pages[0], record, expected)
    return {**record, 'date': expected.isoformat(), 'date_origin': 'original_act_heading',
            'kind': 'institution_act_signed_date_lead', 'listing_url': listing.url, 'sha256': digest(response.raw)}


def _require_signed_heading(page, record, expected):
    first = normalized(page[:1700])
    head = SIGNED.search(first)
    if (not first.startswith('camara dos deputados') or head is None
            or (str(int(head[1])), head[2], expected.year) != (record['serial'], record['issuer_code'], record['year'])
            or dates(head[3]) != {expected.isoformat()}):
        raise SourceFailure('camara_recruitment_original_heading_mismatch')


def scan_camara_recruitment(home, window, fetch, result):
    """Retain current catalog structure and original candidates with independently proved signed dates."""
    listing = _navigate_docs(home, fetch)
    cohorts, records = _catalog(listing, window)
    unknown, attempted = 0, 0
    for record in records:
        try:
            day = _path_date(record['url'])
            if day is None:
                unknown += 1
                continue
            if window[0] <= day <= window[1]:
                if attempted == 8:
                    raise SourceFailure('camara_recruitment_document_budget')
                attempted += 1
                result['publications'].append(_original(record, listing, day, fetch))
        except (ValueError, OSError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'url': record['url'], 'kind': 'camara_recruitment_index'})
    result['archive_coverage'].append({'kind': 'camara_recruitment_index', 'status': 'observed', 'url': listing.url,
                                       'listing_urls': [listing.url], 'sha256': digest(listing.raw), 'cohorts': list(cohorts),
                                       'numbered_documents': len(records), 'undated_navigation': unknown,
                                       'originals_attempted': attempted, 'window': [day.isoformat() for day in window]})
    result['gaps'].append({'reason': 'camara_recruitment_publication_window_unqualified', 'url': listing.url,
                           'kind': 'camara_recruitment_index'})
