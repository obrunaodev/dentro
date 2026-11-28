"""Recover complete opening acts from reviewed Minas Gerais and Belo Horizonte checkpoints."""
from datetime import date
from io import BytesIO
from pathlib import Path
import re
import time
import unicodedata
from urllib.parse import parse_qs, urlsplit

from pypdf import PdfReader

from rebuild.core.text import dates, normalized
from rebuild.events.transport import fetch
from rebuild.institutions.source import MAX_RESPONSE
from rebuild.core.encoding import digest
from rebuild.listings import daily_bh_gazette
from rebuild.listings.range_gazettes import MG_ARCHIVE_LIMIT, pdf_from_edition
from rebuild.listings.range_handoff import SHA256, _body
from rebuild.transport.http import MAX_RESPONSE as MAX_EDITION, Response
from rebuild.listings.range_http import OfficialFetch
from rebuild.listings.range_pbh_recruitment import (ARCHIVE, DOM_ACT, HOME, MAX_DATE, MIN_DATE, MODALITIES, MODE,
                                                  PORTAL_PDF, _detail, _index)


MINAS = 'https://www.jornalminasgerais.mg.gov.br/'
MINAS_API = MINAS + 'api/v1/Jornal/'
ROOTS = {'mg-publication': ('mg-jornal', MINAS), 'bh-executive': ('portal', HOME),
         'bh-publication': ('dom', daily_bh_gazette.PUBLISHER)}
EDITAL = re.compile(r'edital\s+n(?:[.°ºo]+)?\s*(\d{1,4})(?:\s*/\s*(\d{4})|,?\s+de\s+\d{1,2}\s+de\s+[a-z]+\s+de\s+(\d{4}))', re.I)
MG_NUMBERED_HEADING = re.compile(
    r'edital [a-z][a-z0-9-]{1,15}(?:/[a-z][a-z0-9-]{1,15}){0,2} n[.°ºo]*\s*(\d{1,4})\s*/\s*(20\d\d)'
)
MG_PUBLISHER = re.compile(r'(?:fundacao|secretaria|universidade|instituto|departamento|autarquia) [a-z].{5,115}')
MG_SCOPE = re.compile(r'^concurso publico (?:de provas (?:e titulos )?)?para (?:o )?provimento de cargos?\b')
PRINTER_MARK = re.compile(r'(?m)^[ \t]*\d+(?:[.,]\d+)?\s+cm\s*-\s*\d{1,2}\s+(\d{5,12})\s*-\s*\d+[ \t]*$')
FOOTER = re.compile(r'(?mi)^[ \t]*Documento assinado eletr[oô]nicamente com fundamento[^\n]*\n'
                    r'[^\n]*autenticidade[^\n]*número (\d+)\.[ \t]*$')
EXCLUDE = re.compile(r'\b(?:retificacao|extrato|homologacao|comunicado|resultado|convocacao|temporari[oa])\b')
MAX_PAGES = 256
MAX_ACT_PAGES = 80


def _source(payload):
    root = payload.get('root') if isinstance(payload, dict) else None
    matched = ROOTS.get(root.get('id')) if isinstance(root, dict) else None
    if (matched is None or matched != (payload.get('adapter'), payload.get('root_url'))
            or payload.get('state') not in ('checked', 'partial', 'empty')):
        raise ValueError('A settled official MG gazette or BH recruitment checkpoint is required')
    stamp = payload.get('day')
    if not isinstance(stamp, str) or date.fromisoformat(stamp).isoformat() != stamp:
        raise ValueError('An exact checkpoint publication day is required')
    return root['id'], date.fromisoformat(stamp)


def _read(bodies, checksum, limit):
    if not isinstance(checksum, str) or not SHA256.fullmatch(checksum):
        raise ValueError('A retained official body digest is required')
    raw = _body(bodies.resolve(), checksum, limit) if isinstance(bodies, Path) else bodies.get(checksum) if isinstance(bodies, dict) else bodies.read(checksum)
    if not isinstance(raw, bytes) or not 0 < len(raw) <= limit or digest(raw) != checksum:
        raise ValueError('Retained official body failed its byte or digest bound')
    return raw


def _request(payload, bodies, url, *, parent, limit, checksum=None):
    rows = [row for row in payload['requests'] if row.get('url') == url and row.get('status') == 200
            and row.get('method') == 'GET' and row.get('parent') == parent and row.get('sha256')]
    if len({row['sha256'] for row in rows}) != 1 or (checksum and rows[0]['sha256'] != checksum):
        raise ValueError('Missing or conflicting exact official GET receipt')
    row = rows[0]
    raw = _read(bodies, row['sha256'], limit)
    if row['bytes'] != len(raw):
        raise ValueError('Retained response byte count differs from its receipt')
    return row, raw


def _pdf(raw, limit):
    if (not isinstance(raw, bytes) or not 0 < len(raw) <= limit or not raw.startswith(b'%PDF-')
            or b'%%EOF' not in raw[-1024:]):
        raise ValueError('Complete bounded original PDF required')
    document = PdfReader(BytesIO(raw))
    if document.is_encrypted or not 1 <= len(document.pages) <= MAX_PAGES:
        raise ValueError('Original PDF has inaccessible or unbounded pages')
    return document.pages


def _edition(payload, bodies, edition):
    url = edition['pdf_url']
    parts = urlsplit(url)
    expected_listing = MINAS_API + 'ObterEdicaoPorDataPublicacao?dataPublicacao=' + payload['day']
    expected_edition = MINAS_API + 'ObterEdicaoPorId/' + str(edition['id'])
    if (edition['date'] != payload['day'] or edition['listing_url'] != expected_listing
            or edition['url'] != expected_edition or url not in (expected_listing, expected_edition)
            or parts.hostname != urlsplit(MINAS).hostname or edition.get('pdf_page_offset') != 0):
        raise ValueError('MG edition lies outside the exact-date gazette protocol')
    if url != expected_listing:
        _request(payload, bodies, expected_listing, parent=edition['listing_parent'], limit=MG_ARCHIVE_LIMIT)
    recorded, archive = _request(payload, bodies, url, parent=edition['pdf_parent'], limit=MG_ARCHIVE_LIMIT,
                                 checksum=edition['pdf_response_sha256'])
    pdf = pdf_from_edition(archive, edition)
    pages = _pdf(pdf, MAX_EDITION)
    if len(pages) != edition['pdf_expected_pages']:
        raise ValueError('MG original PDF physical page count changed')
    return pdf, pages, recorded


def _identity(text):
    match = EDITAL.search(normalized(text))
    return (str(int(match[1])), match[2] or match[3]) if match else None


def _mg_publisher_opening(lines):
    if (len(lines) < 4 or not MG_PUBLISHER.fullmatch(normalized(lines[0]))
            or EXCLUDE.search(normalized(' '.join(lines[:3])))):
        return None
    heading = 2 if MG_SCOPE.match(normalized(lines[1])) else 1
    number = MG_NUMBERED_HEADING.fullmatch(normalized(lines[heading]))
    scope_and_declaration = normalized(' '.join(lines[1:heading] + lines[heading+1:]))
    authority = normalized(lines[0]).partition(' - ')[0]
    if (number is None or int(number[1]) == 0 or not MG_SCOPE.match(scope_and_declaration)
            or authority not in scope_and_declaration
            or not re.search(r'\btornam? public[oa],? (?:a realizacao|a abertura|que estao abertas as inscricoes)\b',
                             scope_and_declaration)):
        return None
    return lines[heading], lines[0], (str(int(number[1])), number[2])


def _mg_opening(text):
    # An opening must start at a page boundary or directly after an official press marker.
    lines = [line.strip() for line in text[:1200].splitlines() if line.strip()]
    if published := _mg_publisher_opening(lines):
        return published
    heading = re.match(r'\s*concurso p[úu]blico\b(?:(?!\n\s*\n).){0,520}?\bedital\s+n', text, re.I | re.S)
    if not heading:
        return None
    lines = [line.strip() for line in text[:950].splitlines() if line.strip()]
    index = next((num for num, line in enumerate(lines[:7]) if _identity(line)), None)
    if index is None or EXCLUDE.search(normalized(' '.join(lines[:index + 1]))):
        return None
    following = normalized(' '.join(lines[index + 1:]))
    issuer = re.search(r'(?i)\b(?:presidente|reitor[ao]?|diretor[ao]?|secretari[oa])\s+d[aoe]\s+(.{12,240}?)\s*,',
                       ' '.join(lines[index + 1:]))
    if not issuer or not re.search(r'\b(?:torna[m]? public[oa]|abertura das inscricoes)\b', following):
        return None
    return ' '.join(lines[:index + 1]), issuer[1], _identity(lines[index])


def _mg_interval(text, day, physical):
    header = re.match(r'\s*([^\n]+)\n', text)
    footer = FOOTER.search(text)
    if not header or not footer:
        return None
    caption = normalized(header[1])
    if ('diariodoexecutivo' not in caption.replace(' ', '') or not re.search(rf'\b{physical}\b', caption)
            or not footer[1].startswith('3' + day.strftime('%Y%m%d')) or not footer[1].endswith(str(physical))):
        return None
    return header.end(), footer.start()


def _mg_segments(pages, publication_day, first, last):
    for physical, page in enumerate(pages[first - 1:last], first):
        text = page.extract_text()
        interval = _mg_interval(text, publication_day, physical)
        if interval is None:
            yield physical, text, None, None, None
            continue
        start, stop = interval
        for marker in PRINTER_MARK.finditer(text, start, stop):
            yield physical, text, start, marker.end(), marker
            start = marker.end()
        if text[start:stop].strip():
            yield physical, text, start, stop, None


def _mg_acts(edition, pages, publication_day, *, first=1, last=None):
    active = None
    for physical, text, start, stop, marker in _mg_segments(pages, publication_day, first, last):
        if start is None:
            active = None
            continue
        opening = _mg_opening(text[start:stop])
        if opening:
            active = (opening, {})
        if active is None:
            continue
        (title, agency, (number, year)), owned = active
        owned[physical] = (text, start, stop)
        if marker is None and len(owned) < MAX_ACT_PAGES:
            continue
        active = None
        # A press marker identifies one act. All annex labels in its signed body must have a heading.
        if marker is None or len(owned) < 2 or not _complete_annexes(
                '\n'.join(t[a:b] for t, a, b in owned.values()), inline=True):
            continue
        yield {'source': 'mg', 'publisher_kind': 'jornal_minas_gerais', 'date': publication_day.isoformat(),
               'publication_id': marker[1], 'title': title, 'agency': agency, 'notice_number': number,
               'notice_year': year, 'listing_url': edition['listing_url'], 'gazette_url': edition['pdf_url'],
               'source_url': edition['pdf_url'], 'edition_id': edition['id'], 'page_start': next(iter(owned)),
               'page_end': physical}, owned


def _annex_citations(text):
    number = r'(?:[ivxlcdm]{1,8}|[1-9]\d?)\b'
    groups = re.findall(r'\banexos?\s+(' + number + r'(?:\s*(?:,|e\b|a\b|até\b|[-–])\s*'
                        + number + r')*)', text, re.I)
    return {value.upper() for group in groups for value in re.findall(r'\b' + number, group, re.I)}


def _titled_annexes(text):
    # An early list of annex titles is not evidence that any annex was attached.
    final = re.search(r'(?im)^[ \t]*(?:\d+[. \t-]*)?(?:DAS? |DOS? )?DISPOSIÇÕES (?:GERAIS|FINAIS)\s*$', text)
    if not final:
        return False
    title = re.compile(r'(?im)^[ \t]*ANEXO[ \t]+([IVXLCDM]{1,8}|[1-9]\d?)'
                       r'(?:[ \t]*[-–—][ \t]*|[ \t]+)([A-ZÀ-Ü][^\r\n;]{2,130})[ \t]*$')
    headings = list(title.finditer(text, final.end()))
    if not headings:
        return False
    values = [match[1].upper() for match in headings]
    romans = 'I II III IV V VI VII VIII IX X XI XII XIII XIV XV XVI XVII XVIII XIX XX'.split()
    expected = [str(i) for i in range(1, len(values)+1)] if values[0].isdigit() else romans[:len(values)]
    if values != expected:
        return False
    cited = _annex_citations(text[:headings[0].start()])
    equivalents = set(expected) | set(str(i) for i in range(1, len(values)+1)) | set(romans[:len(values)])
    if not cited <= equivalents:
        return False
    ends = [m.start() for m in headings[1:]] + [len(text)]
    return all(len(re.findall(r'\b[^\W\d_]{2,}\b', text[h.end():end])) >= 5 for h, end in zip(headings, ends))


def _complete_annexes(text, *, inline=False):
    final = re.compile(r'\b(?:disposicoes finais|disposicoes gerais e finais|disposicoes gerais)\b')
    if not any(final.search(normalized(line)) for line in text.splitlines() if len(line) < 500):
        return False
    divider = re.search(r'(?mi)^[ \t]*ANEXOS[ \t]*$', text) if inline else None
    heading = r'^[ \t]*ANEXO[ \t]+([ivxlcdm]{1,8})'
    if divider:
        # The printed divider separates an inline annex title from its earlier contents listing.
        pattern = re.compile(heading + r'(?:[ \t]+[A-ZÀ-Ü][^\r\n]{2,100})?[ \t]*$', re.M | re.I)
        annexes = list(pattern.finditer(text, divider.end()))
    else:
        annexes = list(re.finditer(heading + r'[ \t]*$', text, re.M | re.I))
    if not annexes:
        return inline and _titled_annexes(text)
    # Later syllabi can cite annexes in separate laws, outside the original edital's own annex inventory.
    cited = _annex_citations(text[:annexes[0].start()])
    titles = [match[1].upper() for match in annexes]
    return titles == 'I II III IV V VI VII VIII IX X XI XII'.split()[:len(titles)] and cited <= set(titles)


def _mg_candidates(payload, bodies, publication_day):
    for edition in payload['editions']:
        if normalized(edition['title']) != 'diario do executivo' or 'pdf_url' not in edition:
            continue
        raw, pages, receipt = _edition(payload, bodies, edition)
        for candidate, owned in _mg_acts(edition, pages, publication_day):
            yield candidate, (raw, len(pages), receipt, owned)


def _bh_print_candidates(payload, publication_day):
    day = publication_day.isoformat()
    editions = {row['id']: row for row in payload['editions'] if row.get('date') == day}
    for act in payload['publications']:
        if act.get('kind') != 'act' or act.get('date') != day:
            continue
        lines = [line.strip() for line in act['title'].splitlines() if line.strip()]
        if len(lines) != 2:
            continue
        heading, caption = lines
        identity = _identity(heading)
        edition = editions.get(act['edition_id'])
        if (not identity or not normalized(heading).startswith('edital ') or EXCLUDE.search(normalized(heading))
                or normalized(caption) != 'concurso publico'
                or edition is None or edition.get('pdf_encoding') != 'pdf' or not DOM_ACT.fullmatch(act['url'])):
            continue
        yield {'source': 'bh', 'publisher_kind': 'dom_belo_horizonte', 'date': day,
               'publication_id': act['publication_id'], 'title': heading, 'heading': heading, 'agency': act['issuer'],
               'notice_number': identity[0], 'notice_year': identity[1], 'listing_url': act['listing_url'],
               'gazette_url': act['url'], 'source_url': edition['pdf_url'], 'edition_id': edition['id'],
               'edition_pdf_sha256': edition['pdf_sha256'], 'edition_pdf_size': edition['pdf_size'],
               'proof_kind': 'dom_edition'}


def _bh_print_interval(text, day, physical):
    header = re.match(r'\s*(\d+)\s*\n([^\n]+)\nBELO HORIZONTE\s*\nPoder Executivo[ \t]*\n', text, re.I)
    footer = re.search(r'(?mi)^Dom[0-9]+\.indd[ \t]+' + str(physical) + r'\b[^\n]*\n'
                       r'Documento assinado digitalmente[^\n]*\nHash da assinatura: [0-9A-F]{20,64}\.', text)
    if header is not None and int(header[1]) == physical:
        caption = header[2]
    elif physical == 1 and (header := re.match(r'\s*BELO HORIZONTE\s*\n([^\n]+)\n', text, re.I)):
        caption = header[1]
    else:
        return None
    if (footer is None or 'diario oficial do municipio' not in normalized(caption)
            or dates(re.sub(r'(?<=\d)[º°]', '', caption)) != {day}):
        return None
    return header.end(), footer.start()


def _print_fold(text):
    # The print edition can insert a hyphen at a column line break inside a word.
    joined = re.sub(r'(?<=\w)[ \t]*-[ \t]*\n[ \t]*(?=\w)', '', text)
    return normalized(joined).replace(' ', '')


def _bh_print_owned(pages, candidate, official):
    heading = re.compile(r'(?mi)^' + re.escape(candidate['heading']) + r'[ \t]*\n+CONCURSO PÚBLICO[ \t]*$')
    if len(set(official['terminal'])) != 2 or any(not 12 <= len(line) <= 180 for line in official['terminal']):
        raise ValueError('DOM native article lacks a bounded identifiable ending')
    ending = re.compile(r'(?mi)^' + r'\s*\n[ \t]*'.join(re.escape(line) for line in official['terminal']) + r'[ \t]*$')
    opening_seen, finishes, owned = 0, [], None
    for physical, page in enumerate(pages, 1):
        text = page.extract_text()
        interval = _bh_print_interval(text, candidate['date'], physical)
        if interval is None:
            owned = None
            continue
        start, stop = interval
        first = heading.search(text, start, stop)
        if first:
            opening_seen += 1
            owned = {} if _print_fold(official['declaration']) in _print_fold(text[first.end():stop]) else None
            start = first.start()
        if owned is None:
            continue
        # Fold accents without changing offsets before looking for the exact HTML end lines.
        folded = ''.join(unicodedata.normalize('NFD', token)[0] for token in text)
        terminal = ending.search(folded, start, stop)
        owned[physical] = (text, start, terminal.end() if terminal else stop)
        if terminal or len(owned) >= MAX_ACT_PAGES:
            if terminal:
                finishes.append(owned)
            owned = None
    if opening_seen != 1 or len(finishes) != 1 or len(finishes[0]) < 2:
        raise ValueError('DOM print does not establish a unique continuous multi-page original act')
    owned, = finishes
    if not _complete_annexes('\n'.join(text[start:stop] for text, start, stop in owned.values())):
        raise ValueError('DOM printed opening lacks its complete annexes and closing provisions')
    return owned


def _bh_print_result(candidate, official, receipt, dom, raw):
    if (_identity(candidate['heading']) != (candidate['notice_number'], candidate['notice_year'])
            or candidate['heading'] != candidate['title'] or candidate['publisher_kind'] != 'dom_belo_horizonte'):
        raise ValueError('DOM act printed heading differs from its publication identity')
    pages = _pdf(raw, MAX_EDITION)
    owned = _bh_print_owned(pages, candidate, official)
    item = dict(candidate, agency=official['agency'], page_start=next(iter(owned)), page_end=next(reversed(owned)))
    return _capture_result(item, raw, len(pages), receipt, owned, dom=dom)


def _portal_response(payload, bodies, url, parent, checksum=None):
    _, raw = _request(payload, bodies, url, parent=parent, limit=MAX_RESPONSE, checksum=checksum)
    return Response(url, raw, 200, {'content-type': 'text/html'})


def _bh_window(query, checkpoint_window):
    parsed = urlsplit(query)
    fields = parse_qs(parsed.query, strict_parsing=True, keep_blank_values=True)
    if (parsed._replace(query='').geturl() != ARCHIVE or set(fields) != {MODE, MIN_DATE, MAX_DATE}
            or fields[MODE] != [MODALITIES[0]] or len(fields[MIN_DATE]) != 1 or len(fields[MAX_DATE]) != 1):
        raise ValueError('PBH official concurso date filter is unrecognized')
    start, stop = fields[MIN_DATE][0], fields[MAX_DATE][0]
    if checkpoint_window is not None and checkpoint_window != [start, stop]:
        raise ValueError('PBH date filter differs from its exact checkpoint window')
    low, high = date.fromisoformat(start), date.fromisoformat(stop)
    if (not 0 <= (high - low).days <= 365 or (start, stop) != (low.isoformat(), high.isoformat())):
        raise ValueError('Invalid bounded PBH official recruitment dates')
    return low, high


def _bh_index(payload, bodies, coverage):
    bounded, roster = coverage['query'], coverage['roster']
    window = _bh_window(bounded['url'], payload.get('window'))
    exact = _portal_response(payload, bodies, bounded['url'], ARCHIVE, bounded['sha256'])
    current = _portal_response(payload, bodies, roster['url'], ARCHIVE, roster['sha256'])
    dated = _index(exact, MODALITIES[0], *(day.isoformat() for day in window))
    entries = _index(current, MODALITIES[0])
    if not dated.keys() <= entries.keys():
        raise ValueError('BH dated recruitments differ from the reviewed official roster')
    return exact, current, dated, window


def _bh_coverage(payload):
    cohorts = [row for row in payload['archive_coverage'] if row.get('kind') == 'pbh-recruitment'
               and row.get('id') == 'pbh-executive-concurso' and row.get('state') in ('partial', 'observed')]
    if len(cohorts) > 1:
        raise ValueError('Multiple BH opening indexes in one checkpoint')
    return cohorts[0] if cohorts and 'query' in cohorts[0] else None


def _bh_candidates(payload, bodies):
    coverage = _bh_coverage(payload)
    if coverage is None:
        return
    exact, roster, dated, window = _bh_index(payload, bodies, coverage)
    for url, (issuer, title) in dated.items():
        proof = [row for row in coverage['pages'] if row['url'] == url]
        if len(proof) != 1:
            continue
        response = _portal_response(payload, bodies, url, roster.url, proof[0]['sha256'])
        detail, rows = _detail(lambda url, parent: response, url, roster.url, MODALITIES[0], issuer,
                               window)
        day = detail['publication_date']
        if day.isoformat() != proof[0]['publication_date'] or not window[0] <= day <= window[1] or _identity(title) is None:
            continue
        matching = [row for row in rows if _identity(row['title']) == _identity(title) and row['date'] == day.isoformat()
                    and not EXCLUDE.search(normalized(row['title']))]
        if len(matching) != 1:
            continue
        candidate = _bh_candidate(matching[0], title, issuer, url, exact.url)
        if candidate:
            yield candidate


def _bh_candidate(row, title, issuer, detail_url, listing_url):
    links = row['attachment_urls']
    acts = [url for url in links if DOM_ACT.fullmatch(url)]
    pdfs = [url for url in links if PORTAL_PDF.fullmatch(url)]
    if len(links) != 2 or len(acts) != 1 or len(pdfs) != 1:
        return None
    number, year = _identity(row['title'])
    return {'source': 'bh', 'publisher_kind': 'dom_belo_horizonte', 'date': row['date'],
            'publication_id': acts[0].rsplit('/', 1)[-1], 'title': title, 'agency': issuer,
            'notice_number': number, 'notice_year': year, 'listing_url': listing_url, 'detail_url': detail_url,
            'source_url': pdfs[0], 'gazette_url': acts[0], 'issuer_route': issuer, 'page_start': 1}


def _bh_receipt(candidate, received, raw):
    url = candidate['source_url']
    if (received.get('requested_url') != url or received.get('url') != url
            or received.get('hops') != [{'url': url, 'status': 200}]
            or received.get('content_type') != 'application/pdf' or received.get('sha256') != digest(raw)):
        raise ValueError('BH original attachment failed exact publisher transfer validation')


def _bh_pages(candidate, raw, receipt):
    _bh_receipt(candidate, receipt, raw)
    pages = _pdf(raw, MAX_RESPONSE)
    native = [page.extract_text() for page in pages]
    issuer, heading = _bh_pdf_identity(candidate, native)
    if not _complete_annexes('\n'.join(native)):
        raise ValueError('BH original attachment lacks complete closing and annex evidence')
    owned = {page: (text, 0, len(text)) for page, text in enumerate(native, 1)}
    return dict(candidate, agency=issuer, page_end=len(pages), title=heading), owned


def _bh_pdf_identity(candidate, native):
    identity = candidate['notice_number'], candidate['notice_year']
    opening = [line.strip() for line in native[0].splitlines() if line.strip()]
    heading = next((line for line in opening[:6] if _identity(line) == identity), None)
    if len(native) < 2 or not heading or 'concurso publico' not in normalized(' '.join(opening[:8])):
        raise ValueError('BH original attachment lacks its exact opening heading')
    agency = None
    issuer = normalized(candidate['issuer_route']).replace('-', ' ')
    for page, text in enumerate(native[1:], 2):
        top = [line.strip() for line in text.splitlines() if line.strip()][:5]
        if (len(top) < 3 or issuer not in normalized(top[0]) or _identity(top[1]) != identity
                or top[2] != str(page) or (agency and normalized(top[0]) != normalized(agency))):
            raise ValueError('BH attachment shows missing, mismatched or discontinuous original pagination')
        agency = top[0]
    return agency, heading


def discover(payload, bodies):
    """Derive bounded opening candidates from a committed MG or BH date checkpoint."""
    root, publication_day = _source(payload)
    if root == 'bh-publication':
        candidates = list(_bh_print_candidates(payload, publication_day))
    elif root == 'bh-executive':
        candidates = list(_bh_candidates(payload, bodies))
    else:
        candidates = [candidate for candidate, _ in _mg_candidates(payload, bodies, publication_day)]
    if len({item['publication_id'] for item in candidates}) != len(candidates):
        raise ValueError('Duplicate native opening identity in one official checkpoint')
    return candidates


def _capture_result(item, raw, physical_count, receipt, owned, *, dom=None, portal=None):
    ranges = [{'page': page, 'start': start, 'end': end, 'text_sha256': digest(text[start:end].encode())}
              for page, (text, start, end) in owned.items()]
    manifest = {**item, 'page_count': physical_count, 'pdf_sha256': digest(raw), 'receipt': receipt, 'ranges': ranges}
    if dom is not None:
        manifest['dom'] = dom
    if portal is not None:
        manifest['portal'] = portal
    return {'manifest': manifest, 'article_text': '\n\f'.join(text[start:end] for text, start, end in owned.values()),
            'owned_pages': owned}


def _portal_capture(payload, retained, candidate):
    coverage = _bh_coverage(payload)
    detail, = [row for row in coverage['pages'] if row['url'] == candidate['detail_url']
               and row['publication_date'] == candidate['date']]
    exact, roster = coverage['query'], coverage['roster']
    requests = [(exact, ARCHIVE), (roster, ARCHIVE), (detail, roster['url'])]
    recorded = [_request(payload, retained, row['url'], parent=parent, limit=MAX_RESPONSE, checksum=row['sha256'])
                for row, parent in requests]
    return [row for row, _ in recorded], {row['sha256']: raw for row, raw in recorded}


def _portal_replay(rows, bodies, manifest):
    if not isinstance(rows, list) or len(rows) != 3:
        raise ValueError('Three exact retained PBH recruitment responses required')
    exact, roster, detail = rows
    day = date.fromisoformat(manifest['date'])
    coverage = {'id': 'pbh-executive-concurso', 'kind': 'pbh-recruitment', 'state': 'observed',
                'query': exact, 'roster': roster, 'pages': [{**detail, 'publication_date': day.isoformat()}]}
    payload = {'archive_coverage': [coverage], 'requests': rows}
    matches = [item for item in _bh_candidates(payload, bodies)
               if item['publication_id'] == manifest['publication_id']]
    if len(matches) != 1:
        raise ValueError('Retained official recruitment row does not bind the same DOM act and PDF')
    return matches[0]


def _bh_capture(candidate, fetcher, gazette_fetcher, portal, portal_bodies):
    url = candidate['source_url']
    received = fetcher(url, [url], time.monotonic() + 45, max_bytes=MAX_RESPONSE)
    raw = received['raw']
    receipt = {key: value for key, value in received.items() if key != 'raw'}
    item, owned = _bh_pages(candidate, raw, receipt)
    dom, bodies = daily_bh_gazette.capture(item, item['title'], item['agency'], fetch_class=gazette_fetcher)
    result = _capture_result(item, raw, len(owned), receipt, owned, dom=dom, portal=portal)
    bodies.update(portal_bodies)
    bodies[digest(raw)] = raw
    replay(result['manifest'], bodies)
    return result, bodies


def _bh_print_capture(payload, bodies, candidate, gazette_fetcher):
    url = candidate['source_url']
    parent = daily_bh_gazette.DAY.format(date=candidate['date'])
    fetched = None
    if any(row.get('url') == url and row.get('status') == 200 for row in payload.get('requests', ())):
        fetched = _request(payload, bodies, url, parent=parent, limit=MAX_EDITION,
                           checksum=candidate['edition_pdf_sha256'])
    act, receipt, dom, staged = daily_bh_gazette.capture_edition(candidate, fetched=fetched, fetch_class=gazette_fetcher)
    return _bh_print_result(candidate, act, receipt, dom, staged[receipt['sha256']]), staged


def capture(payload, bodies, candidate, fetcher=fetch, *, gazette_fetcher=OfficialFetch):
    """Revalidate one exact candidate and return its proof and digest-keyed official evidence bytes."""
    root, publication_day = _source(payload)
    if root == 'bh-publication':
        if candidate not in discover(payload, bodies):
            raise ValueError('BH printed candidate does not match its committed exact-day DOM summary')
        return _bh_print_capture(payload, bodies, candidate, gazette_fetcher)
    if root == 'bh-executive':
        if candidate not in discover(payload, bodies):
            raise ValueError('BH candidate is not an exact unique replay of its committed checkpoint')
        portal, portal_bodies = _portal_capture(payload, bodies, candidate)
        return _bh_capture(candidate, fetcher, gazette_fetcher, portal, portal_bodies)
    available = _mg_candidates(payload, bodies, publication_day)
    exact = [(item, proof) for item, proof in available if item['publication_id'] == candidate['publication_id']]
    if len(exact) != 1 or exact[0][0] != candidate:
        raise ValueError('MG candidate is not an exact unique replay of its committed checkpoint')
    item, (raw, physical_count, receipt, owned) = exact[0]
    archive = _read(bodies, receipt['sha256'], MG_ARCHIVE_LIMIT)
    return _capture_result(item, raw, physical_count, receipt, owned), {digest(raw): raw, receipt['sha256']: archive}


def _mg_replay(manifest, bodies, raw):
    pages = _pdf(raw, MAX_EDITION)
    edition_id = manifest['edition_id']
    day = date.fromisoformat(manifest['date'])
    listing = MINAS_API + 'ObterEdicaoPorDataPublicacao?dataPublicacao=' + day.isoformat()
    detail = MINAS_API + 'ObterEdicaoPorId/' + str(edition_id)
    receipt = manifest['receipt']
    url, checksum = receipt['url'], receipt['sha256']
    archive = _read(bodies, checksum, MG_ARCHIVE_LIMIT)
    if (url not in (listing, detail) or receipt.get('status') != 200 or receipt.get('method') != 'GET'
            or receipt.get('bytes') != len(archive) or len(pages) != manifest['page_count']):
        raise ValueError('MG official edition receipt differs from its exact article evidence')
    edition = {'id': edition_id, 'date': day.isoformat(), 'title': 'Diário do Executivo', 'pdf_url': url,
               'listing_url': listing, 'pdf_encoding': 'mg-caderno-json-base64', 'pdf_response_sha256': checksum,
               'pdf_page_offset': 0, 'pdf_expected_pages': len(pages)}
    if pdf_from_edition(archive, edition) != raw:
        raise ValueError('MG PDF differs from its official encoded edition')
    first, last = manifest['page_start'], manifest['page_end']
    if (type(first) is not int or type(last) is not int or not 1 <= first < last <= len(pages)
            or last - first >= MAX_ACT_PAGES):
        raise ValueError('MG article bounds lie outside the exact edition')
    matches = [(item, owned) for item, owned in _mg_acts(edition, pages, day, first=first, last=last)
               if item['publication_id'] == manifest['publication_id']]
    if len(matches) != 1:
        raise ValueError('MG exact printed article could not be replayed uniquely')
    (item, owned), = matches
    return _capture_result(item, raw, len(pages), receipt, owned)


def replay(manifest, bodies):
    """Recompute bounded native article evidence from its exact retained official source bodies."""
    if not isinstance(manifest, dict) or not isinstance(bodies, dict):
        raise ValueError('Exact capture manifest and content-addressed bodies required')
    raw = _read(bodies, manifest.get('pdf_sha256'), MAX_EDITION)
    if manifest.get('source') == 'mg':
        result = _mg_replay(manifest, bodies, raw)
    elif manifest.get('source') == 'bh' and manifest.get('proof_kind') == 'dom_edition':
        candidate = {key: value for key, value in manifest.items()
                     if key not in ('page_count', 'pdf_sha256', 'receipt', 'ranges', 'dom', 'portal', 'page_start', 'page_end')}
        act = daily_bh_gazette.replay_edition(candidate, manifest['dom'], manifest['receipt'], bodies, raw)
        result = _bh_print_result(candidate, act, manifest['receipt'], manifest['dom'], raw)
    elif manifest.get('source') == 'bh':
        candidate = _portal_replay(manifest['portal'], bodies, manifest)
        item, owned = _bh_pages(candidate, raw, manifest['receipt'])
        declaration = daily_bh_gazette.replay(manifest['dom'], bodies, item, item['title'], item['agency'])
        # The PDF reader can split a printed word at a text object boundary.
        if declaration.replace(' ', '') not in normalized(owned[1][0]).replace(' ', ''):
            raise ValueError('DOM declaration differs from the same opening in the official attachment')
        result = _capture_result(item, raw, len(owned), manifest['receipt'], owned,
                                 dom=manifest['dom'], portal=manifest['portal'])
    else:
        raise ValueError('Unsupported local gazette source')
    if result['manifest'] != manifest:
        raise ValueError('Retained local gazette capture manifest differs from exact native replay')
    return result


def literal_proof(captured, literal, *, page=None):
    """Locate one exact literal in the owned article and return its native physical word bounds."""
    if (not isinstance(literal, str) or not literal.strip() or len(literal) > 500
            or page is not None and (type(page) is not int or page < 1)):
        raise ValueError('A bounded native source literal and physical page are required')
    words = literal.split()
    exact = []
    for physical, (text, start, end) in captured['owned_pages'].items():
        if page is not None and page != physical:
            continue
        spans = list(re.finditer(r'\S+', text))
        for index, span in enumerate(spans):
            last = index + len(words)
            if span.start() < start or last > len(spans) or spans[last - 1].end() > end:
                continue
            if span.group() == words[0] and [word.group() for word in spans[index:last]] == words:
                exact.append({'page': physical, 'word_start': index, 'word_end': last, 'text': ' '.join(words)})
    if len(exact) != 1:
        raise ValueError('Literal does not identify one exact owned source range')
    return exact[0]


def authorization_proof(captured, literal, *, page):
    """Bind a normalized citation to unique original words on its owned physical page."""
    wanted = literal.split()
    if not wanted or page not in captured['owned_pages']:
        raise ValueError('A printed authorization and its physical page are required')
    text, start, end = captured['owned_pages'][page]
    words = text[start:end].split()
    names = [normalized(word) for word in words]
    end_word = wanted[-1].rstrip('.,;:')
    matches = []
    for offset, name in enumerate(names):
        stop = offset + len(wanted)
        if name == wanted[0] and stop <= len(names) and names[offset:stop - 1] == wanted[:-1]:
            if names[stop - 1].rstrip('.,;:') == end_word:
                matches.append(' '.join(words[offset:stop]))
    if len(matches) != 1:
        raise ValueError('Authorization must identify one exact owned source range')
    return literal_proof(captured, matches[0], page=page)
