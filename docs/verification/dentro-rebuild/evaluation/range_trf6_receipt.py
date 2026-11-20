"""Independently assess TRF6 notice inventory and original court PDF receipts."""
from collections import defaultdict
from datetime import date, datetime
from io import BytesIO
import re
import unicodedata

from range_receipt import digest, require


KIND = 'trf6_administrative_notice_index'
LIBRARY = re.compile(r'https://(?:portal|sistemas|www)\.trf1\.jus\.br/dspace/handle/123/[1-9][0-9]{0,10}')


def _plain(value):
    return ' '.join(''.join(ch for ch in unicodedata.normalize('NFKD', value.casefold())
                            if not unicodedata.combining(ch)).split())


def _labelled_route(html, source, target, caption, link):
    return any(_plain(html.text(anchor)) == caption and link(html, anchor, source) == target
               for anchor in html.select('a[href]'))


def _table_rows(html, scope):
    tables = [html.select('tr', container) for container in html.select(scope)]
    candidates = [rows for rows in tables if rows and
                  [_plain(html.text(cell)) for cell in html.select('td', rows[0])] == ['data da publicacao', 'ato']]
    require(len(candidates) == 1 and 2 <= len(candidates[0]) <= 2000, 'TRF6 notice table is absent or ambiguous')
    return candidates[0][1:]


def _calendar(stamp, version):
    if version == 2:
        require(re.fullmatch(r'[0-9]{2}/[0-9]{2}/?[0-9]{4}', stamp), 'Invalid TRF6 publication stamp')
        stamp = f'{stamp[:5]}/{stamp[-4:]}'
    return datetime.strptime(stamp, '%d/%m/%Y').date().isoformat()


def _notice(html, cells, base, link):
    _, description = cells
    anchors = html.select('a[href]', description)
    url, = {link(html, anchor, base) for anchor in anchors}
    require(url and LIBRARY.fullmatch(url), 'Unverified TRF6 notice document')
    title = ' '.join(html.text(anchor) for anchor in anchors)
    require(title, 'Missing TRF6 notice title')
    return url, title, html.text(description).removeprefix(title).strip()


def _mirror(html, base, link):
    by_url = defaultdict(set)
    for row in _table_rows(html, 'table'):
        cells = html.select('td', row)
        try:
            url, title, description = _notice(html, cells, base, link)
            stamp = _calendar(html.text(cells[0]), 2)
        except ValueError:
            if len(cells) == 2:
                for anchor in html.select('a[href]', cells[1]):
                    target = link(html, anchor, base)
                    if target:
                        by_url[target].add(None)
            continue
        by_url[url].add((stamp, title, description))
    return by_url


def _corroborate(rows, pending, legacy, window):
    checked, disagreements, recovered = dict(rows), [], 0
    for url, (stamp, title, description) in rows.items():
        for entry in legacy.get(url, ()):
            if entry and entry[1:] == (title, description) and entry[0] != stamp and any(
                    window[0] <= value <= window[1] for value in (stamp, entry[0])):
                disagreements.append({'url': url, 'primary_date': stamp, 'corroborating_date': entry[0]})
    for url, title, description in sorted(pending):
        evidence = legacy.get(url, set())
        if len(evidence) == 1 and None not in evidence:
            match, = evidence
            if match[1:] == (title, description) and checked.get(url, match) == match:
                checked[url] = match
                recovered += 1
    return checked, recovered, sorted(disagreements, key=lambda item: (item['url'], item['corroborating_date']))


def _inventory(html, listing, window, link, version):
    groups, pending, dated, invalid = defaultdict(set), set(), [], 0
    stamps = set()
    for item in _table_rows(html, 'figure.wp-block-table'):
        cells = html.select('td', item)
        stamp, day = html.text(cells[0]) if cells else '', None
        try:
            if stamp or version == 1:
                day = _calendar(stamp, version)
                stamps.add(day)
            url, title, description = _notice(html, cells, listing, link)
        except ValueError:
            if version == 1 or day is None or window[0] <= day <= window[1]:
                invalid += 1
            continue
        if day:
            dated.append((url, day, title, description))
            groups[url].add((day, title, description))
        else:
            pending.add((url, title, description))
    if version == 1:
        dates = [entry[1] for entry in dated]
        rows = {(url, day): (day, title, '') for url, day, title, _ in dated}
        ordered = dates == sorted(dates, reverse=True) and len(rows) == len(dates)
        return rows, pending, dates, invalid, ordered
    for url, title, description in pending:
        groups[url].add((None, title, description))
    conflicting = {url for url, entries in groups.items() if
                   len({entry[1:] for entry in entries if entry[0] is None}) > 1
                   or len([entry for entry in entries if entry[0] is not None]) > 1}
    rows = {url: (day, title, description) for url, day, title, description in dated if url not in conflicting}
    return rows, {item for item in pending if item[0] not in conflicting}, stamps, invalid + len(conflicting), True


def _outcome(row, url, parent):
    evidence = {request['status'] for request in row['requests'] if request['url'] == url
                and request['parent'] == parent and request['method'] == 'GET'
                and request['status'] is not None}
    require(len(evidence) <= 1, 'Conflicting exact DSpace outcomes')
    status = next(iter(evidence), None)
    return status if status is not None and not 300 <= status < 400 else None


def _dspace(row, url, listing, receipts, bodies, html_type, link):
    status = _outcome(row, url, listing)
    route = {'item_url': url, 'item_status': status}
    if status != 200:
        return route
    parent, key = receipts[url]
    require(parent == listing, 'DSpace item lost its notice parent')
    route['item_sha256'] = key
    try:
        html = html_type(bodies.read(key))
    except ValueError:
        return route
    urls = {link(html, anchor, url) for anchor in html.select('a[href]')
            if _plain(html.text(anchor)) == 'visualizar/abrir'}
    prefix = url.replace('/handle/', '/bitstream/') + '/'
    if len(urls) == 1:
        target, = urls
        if target and target.startswith(prefix) and re.fullmatch(r'[1-9][0-9]*/[\w.%()-]+\.pdf',
                                                                target.removeprefix(prefix), re.I):
            status = _outcome(row, target, url)
            route.update(bitstream_url=target, bitstream_status=status)
            if status == 200:
                require(receipts[target][0] == url, 'DSpace bitstream lost its item parent')
                route['bitstream_sha256'] = receipts[target][1]
    return route


def _act(value, issuer):
    literal = r'edital n[.o°]? ([1-9][0-9]{0,10})(.*?), de ([0-9]{1,2}) de ([a-z]+) de ([0-9]{4})'
    match = re.fullmatch(literal, _plain(value))
    require(match and (not issuer or match[2]) and (
        not match[2] or re.fullmatch(r' [-–—] trf da 6a regiao', match[2])), 'Unverified TRF6 act caption')
    months = 'janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro'.split()
    return int(match[1]), date(int(match[5]), months.index(match[4]) + 1, int(match[3])).isoformat()


def _roles(text):
    parts = re.split(r' (?:dos? )?quadros? de pessoal ', _plain(text), maxsplit=1)
    role_text = parts[0].partition(' cargos de ')[2]
    return tuple(re.split(r' e (?:de )?', role_text, maxsplit=1))


def _checked_pdf(raw, signature, ordinal, roles):
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    require(0 < len(raw) <= 16 * 1024 * 1024 and raw.startswith(b'%PDF-') and b'%%EOF' in raw[-1024:],
            'Unbounded or incomplete TRF6 PDF')
    try:
        with BytesIO(raw) as body:
            pdf = PdfReader(body)
            require(not pdf.is_encrypted and 1 <= len(pdf.pages) <= 250, 'Invalid TRF6 PDF page count')
            count, first = len(pdf.pages), pdf.pages[0].extract_text()
    except PdfReadError as error:
        raise ValueError('Unreadable original TRF6 PDF') from error
    lines = [_plain(line) for line in first.splitlines() if line.strip()]
    require(lines.count('diario oficial da uniao') == 1 and
            lines.count('orgao: poder judiciario/tribunal regional federal da 6a regiao') == 1,
            'TRF6 PDF has no original court and gazette identity')
    acts = [line for line in lines if line.startswith('edital ')]
    dates = [line.split('|')[0].removeprefix('publicado em: ').strip()
             for line in lines if line.startswith('publicado em: ') and '| edicao:' in line]
    require(len(acts) == len(dates) == 1 and _act(acts[0], True) == signature,
            'Official TRF6 act or date differs from its listing')
    text = ' '.join(lines)[:6500]
    require(f'{ordinal}o concurso publico para ' in text and
            'o presidente do tribunal regional federal da 6a regiao,' in text
            and 'torna publica a realizacao de concurso publico para ' in text,
            'TRF6 PDF has no verified opening decision')
    heading = text.split(f'{ordinal}o concurso publico para ', 1)[1].split(' o presidente ', 1)[0]
    operative = text.split('torna publica a realizacao de concurso publico para ', 1)[1].split(' mediante ', 1)[0]
    require(_roles(heading) == _roles(operative) == roles and
            'da justica federal de 1o e 2o graus da 6a regiao' in operative,
            'TRF6 PDF opening differs from the court lead')
    return count, digest(first.encode()), _calendar(dates[0], 2)


def _attachment(row, lead, base, description, home, receipts, bodies, html_type, link):
    claimed = lead['alternative_document']
    menu = home + 'concursos-2/'
    staff = menu + 'concursos-servidores/'
    documents = staff + 'editaisedocumentos/'
    for source, dest, caption in ((home, menu, 'concursos'), (menu, staff, 'servidores'),
                                  (staff, documents, 'editais e demais documentos do concurso')):
        require(dest in receipts and receipts[dest][0] == source and
                _labelled_route(html_type(bodies.read(receipts[source][1])), source, dest, caption, link),
                'TRF6 staff documents are not rooted in court navigation')

    roles = _roles(description)
    staff_html = html_type(bodies.read(receipts[staff][1]))
    content, = staff_html.select('div.ct-inner-content')
    ordinal = claimed['competition_number']
    require(type(ordinal) is int and 1 <= ordinal <= 99 and len(roles) == 2 and all(roles),
            'TRF6 opening lost the explicit competition identity')
    ordinals = dict(zip('i ii iii iv v vi vii viii ix x'.split(), range(1, 11)))
    description_match = re.fullmatch(
        r'edital do ([1-9][0-9]?o|[ivx]+) concurso publico para (?:a )?formacao de cadastro (?:de )?reserva '
        r'(?:em|nos) cargos de .+ da justica federal de 1o e 2o graus\.', _plain(description))
    require(description_match and (ordinals.get(description_match[1]) == ordinal or
            description_match[1] == f'{ordinal}o'), 'TRF6 notice is not the same staff opening')
    headings = [_plain(staff_html.text(node)) for node in staff_html.select('p', content)]
    require(sum(text.startswith(f'{ordinal}o concurso publico para ') and _roles(text) == roles
                and text.endswith('da justica federal de 1o e 2o graus da 6a regiao') for text in headings) == 1,
            'TRF6 staff cohort does not match the notice')
    signature = _act(base['title'], False)
    listing = html_type(bodies.read(receipts[documents][1]))
    content, = listing.select('div.ct-inner-content')
    require(any(_plain(listing.text(node)) == f'editais e demais documentos do {ordinal}o concurso publico trf6 - justica federal'
                and any(listing.nodes[parent][0] == 'head' for parent in listing.nodes[node][2])
                for node in listing.select('title')), 'TRF6 staff document index has a different cohort')
    candidates = []
    for item in listing.select('li', content):
        if any(listing.nodes[parent][0] == 'li' for parent in listing.nodes[item][2]):
            continue
        stamp, _, heading = listing.text(item).partition(':')
        heading, label, _ = heading.strip().partition(' Formato PDF')
        try:
            if not label or _act(heading, True) != signature:
                continue
            day = _calendar(stamp, 2)
        except ValueError:
            continue
        anchors = [anchor for anchor in listing.select('a[href]', item) if _plain(listing.text(anchor)) == 'formato pdf'
                   and sum(listing.nodes[parent][0] == 'li' for parent in listing.nodes[anchor][2]) == 2]
        require(len(anchors) == 1, 'TRF6 opening has ambiguous original PDFs in its form list')
        candidates.append((link(listing, anchors[0], documents), day))
    require(len(candidates) == 1, 'Staff index has no unique matching act')
    (url, published), = candidates
    require(url and url.startswith(home + 'wp-content/uploads/') and url.endswith('.pdf') and url in receipts
            and receipts[url][0] == documents, 'TRF6 opening did not retain the nested PDF')
    raw = bodies.read(receipts[url][1])
    pages, page_text, pdf_day = _checked_pdf(raw, signature, ordinal, roles)
    original = _dspace(row, base['url'], base['listing_url'], receipts, bodies, html_type, link)
    require(claimed == {
        'kind': 'trf6_staff_opening_document', 'url': url, 'sha256': digest(raw), 'bytes': len(raw), 'pages': pages,
        'first_page_text_sha256': page_text, 'original_route': original,
        'original_status': original.get('bitstream_status', original['item_status']), 'listing_url': documents,
        'staff_publication_date': published, 'pdf_publication_date': pdf_day, 'issuer': 'Tribunal Regional Federal da 6ª Região',
        'act_number': signature[0], 'act_date': signature[1], 'competition_number': ordinal,
    }, 'Claimed TRF6 attachment differs from the retained opening and route')


def verify_trf6(row, home, index, receipts, bodies, window, html_type, link):
    """Reconstruct qualified inventory and document identity from retained source bodies."""
    charter = home + 'carta-de-servicos-trf6/'
    hub = home + 'institucional/publicacoes/'
    listing = hub + 'editais/'
    require(index['url'] == listing and index['kind'] == KIND and index['listing_urls'] == [listing]
            and listing in receipts and receipts[listing] == (hub, index['sha256']) and not row['editions'],
            'TRF6 notice index has no official publication navigation')
    for source, dest, caption in ((home, charter, 'carta de servicos'), (charter, hub, 'publicacoes'),
                                  (hub, listing, 'atos administrativos editais')):
        require(dest in receipts and receipts[dest][0] == source and
                _labelled_route(html_type(bodies.read(receipts[source][1])), source, dest, caption, link),
                'TRF6 notice page is missing an official link')
    version = index.get('inventory_version', 1)
    require(type(version) is int and version in (1, 2), 'Unknown TRF6 inventory version')
    rows, pending, dates, invalid, ordered = _inventory(html_type(bodies.read(index['sha256'])),
                                                       listing, window, link, version)
    count = len(dates)
    if version == 2:
        mirror = home + 'editais/'
        evidence = index.get('date_corroboration')
        if evidence is not None:
            require(pending and mirror in receipts and receipts[mirror] == (home, evidence['sha256']),
                    'TRF6 date corroboration has no exact older publisher response')
            archived = _mirror(html_type(bodies.read(evidence['sha256'])), mirror, link)
            rows, recovered, disagreements = _corroborate(rows, pending, archived, window)
            expected = {'url': mirror, 'sha256': evidence['sha256'], 'recovered_rows': recovered}
            if disagreements:
                expected['date_disagreements'] = disagreements
                require(any(gap['kind'] == KIND and gap['url'] == mirror and
                            gap['reason'] == 'trf6_legacy_notice_date_disagreement' for gap in row['gaps']),
                        'TRF6 date disagreement lacks a scoped gap')
            require(evidence == expected, 'TRF6 date corroboration differs from its rows')
            invalid += len(disagreements) - recovered
        invalid += len(pending)
        dates.update(day for day, _, _ in rows.values())
        count = len(rows)
    require(dates and index['date_bounds'] == [min(dates), max(dates)] and index['rows'] == count
            and index['unqualified_rows'] == invalid, 'TRF6 dated inventory differs from the official body')
    qualified = not invalid and ordered and min(dates) < window[0] <= window[1] < max(dates)
    require(index['status'] == ('qualified' if qualified else 'partial'), 'TRF6 notice bounds disagree with its status')
    leads = [({'kind': 'institution_archive_lead', 'url': url[0] if version == 1 else url, 'listing_url': listing,
               'date': day, 'title': title[:500], 'date_origin': KIND}, description)
             for url, (day, title, description) in rows.items() if window[0] <= day <= window[1]]
    claimed = [lead for lead in row['publications'] if lead.get('date_origin') == KIND]
    require(len(claimed) == len(leads), 'TRF6 notice leads differ from the exact official rows')
    for lead, (base, description) in zip(claimed, leads):
        require({key: value for key, value in lead.items() if key != 'alternative_document'} == base,
                'TRF6 notice lead differs from the official row')
        if 'alternative_document' in lead:
            require(version == 2, 'TRF6 legacy receipt cannot claim an alternate document')
            _attachment(row, lead, base, description, home, receipts, bodies, html_type, link)
