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
from rebuild.listings.official_word_text import paragraphs


CHAMBER = 'https://www.camara.leg.br'
PORTAL = 'https://www2.camara.leg.br'
ROOTS = (('Transparência', CHAMBER + '/transparencia/'), ('Recursos Humanos', CHAMBER + '/transparencia/recursos-humanos'),
         ('Concursos', PORTAL + '/transparencia/recursos-humanos/concursos'),
         ('Editais', PORTAL + '/transparencia/recursos-humanos/concursos/editais'))
SCOPE = PORTAL + '/transparencia/recursos-humanos/concursos'
NOTICE = re.compile(r'^edital (cd(?:/[a-z]{2,6})?) (\d{1,6})/(20\d\d)\b')
PRINT_DATE = r'(\d{1,2}[º°]? de [a-z]+ de 20\d\d)'
SIGNED = re.compile(r'edital n[º°o.]? (\d{1,6})\s*[-–—]\s*(cd(?:/[a-z]{2,8})?|camara dos deputados)'
                    r'(?:\s*[-–—]\s*[a-z ]{2,70})?,? de ' + PRINT_DATE + r'\.?')
NUMBERED = re.compile(r'edital (cd/[a-z]{2,12}) n[º°o.]? (\d{1,6})/(20\d\d)')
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
    media = response.headers.get('content-type', '').partition(';')[0].lower()
    if response.url != record['url'] or response.status != 200:
        raise SourceFailure('camara_recruitment_original_response_unverified')
    if media == 'application/pdf':
        text = '\n'.join(_pdf_text(response.raw, fetch.deadline)[:12])
    elif media == 'application/vnd.openxmlformats-officedocument.wordprocessingml.document':
        text = paragraphs(response.raw)
    else:
        raise SourceFailure('camara_recruitment_original_format_unqualified')
    day, issuer = _require_signed_heading(text, record, None)
    return {**record, 'date': day.isoformat(), 'date_origin': 'original_act_heading', 'printed_issuer_code': issuer,
            'filename_date': expected.isoformat() if expected else None,
            'kind': 'institution_act_signed_date_lead', 'listing_url': listing.url, 'sha256': digest(response.raw)}


def _require_signed_heading(text, record, expected):
    lines = [normalized(line.replace('!', ' ')) for line in text[:2200].splitlines() if line.strip()]
    head = next((line for line in lines[:8] if line.startswith('edital ')), '')
    match, numbered = SIGNED.fullmatch(head), NUMBERED.fullmatch(head)
    if not lines or lines[0] != 'camara dos deputados' or not (match or numbered):
        raise SourceFailure('camara_recruitment_original_heading_mismatch')
    if match:
        serial, issuer, stamp = match.groups()
        issuer = 'cd' if issuer == 'camara dos deputados' else issuer
        cohort = normalized(record.get('cohort', '')).removeprefix('concurso ')
        acronym = ''.join(word[0] for word in cohort.split())
        # Some index captions transpose letters. Require the expanded cohort on the original's masthead as well.
        paired = (record['issuer_code'].startswith('cd/') and issuer == 'cd/' + acronym
                  and sorted(record['issuer_code'][3:]) == sorted(acronym) and cohort in ' '.join(lines[:lines.index(head)]))
        matches_issuer = issuer == record['issuer_code'] or paired
    else:
        issuer, serial, year = numbered.groups()
        body = re.split(r'(?im)^\s*anexo\s+[IVX0-9]+\b', text[:90_000], maxsplit=1)[0]
        stamps = [m[1] for line in body.splitlines() if (m := re.fullmatch(r'brasilia, ' + PRINT_DATE + r'[.]?', normalized(line)))]
        if len(stamps) != 1 or int(year) != record['year']:
            raise SourceFailure('camara_recruitment_original_dateline_unverified')
        stamp, = stamps
        matches_issuer = record['issuer_code'] in (issuer, issuer.partition('/')[0])
    found = dates(stamp.replace('º', '').replace('°', ''))
    day = date.fromisoformat(found.pop()) if len(found) == 1 else None
    if (not day or day.year != record['year'] or str(int(serial)) != record['serial']
            or not matches_issuer or expected is not None and expected != day):
        raise SourceFailure('camara_recruitment_original_heading_mismatch')
    return day, issuer


def scan_camara_recruitment(home, window, fetch, result):
    """Retain current catalog structure and original candidates with independently proved signed dates."""
    listing = _navigate_docs(home, fetch)
    cohorts, records = _catalog(listing, window)
    checked, attempted = [], 0
    # Preserve date-hinted candidates when a large archive reaches its document or transport budget.
    ordered = sorted(records, key=lambda row: not (window[0] <= (_path_date(row['url']) or date.min) <= window[1]))
    for record in ordered[:48]:
        try:
            attempted += 1
            original = _original(record, listing, _path_date(record['url']), fetch)
            checked.append({k: original[k] for k in ('url', 'sha256', 'date', 'filename_date', 'printed_issuer_code')})
            if window[0].isoformat() <= original['date'] <= window[1].isoformat():
                result['publications'].append(original)
        except (ValueError, OSError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'url': record['url'], 'kind': 'camara_recruitment_index'})
    if attempted < len(records):
        result['gaps'].append({'reason': 'camara_recruitment_document_budget', 'url': listing.url,
                               'unvisited': len(records) - attempted})
    result['archive_coverage'].append({'kind': 'camara_recruitment_index', 'status': 'observed', 'url': listing.url,
                                       'listing_urls': [listing.url], 'sha256': digest(listing.raw), 'cohorts': list(cohorts),
                                       'numbered_documents': len(records), 'signed_date_originals': checked,
                                       'undated_navigation': sum(_path_date(r['url']) is None for r in records),
                                       'originals_attempted': attempted, 'window': [day.isoformat() for day in window]})
    result['gaps'].append({'reason': 'camara_recruitment_publication_window_unqualified', 'url': listing.url,
                           'kind': 'camara_recruitment_index'})
