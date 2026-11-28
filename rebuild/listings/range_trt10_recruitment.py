"""Inventory TRT10 staff recruitment dossiers linked by the court's transparency portal."""
from datetime import date, datetime
import re
from urllib.parse import urlsplit

from rebuild.core.text import dates, normalized
from rebuild.core.encoding import digest
from rebuild.listings.authorization_leads import authorization_kind
from rebuild.listings.daily_dou_article import _Article
from rebuild.listings.range_archive import _url, read_archive_html
from rebuild.listings.range_content import _pdf_text
from rebuild.transport.http import MIB, SourceFailure
from rebuild.transport.bodies import retain
from rebuild.listings.range_trt10_organizer import CDN, EVENT, EVENT_HOST, NOTICE, organizer_event


KIND = 'trt10_staff_recruitment_archive'
DOSSIERS = '/institucional/concursos/'
DOSSIER = re.compile(r'([a-z0-9_]{1,64})/index[.]php')
MENU = re.compile(r'idTRT10M=[1-9][0-9]{0,5}')
CAPTION_YEAR = re.compile(r'concurso publico para (.+) - (\d{4})(?:/(\d{4}))?')
DOU = re.compile(r'/(?:en/)?web/dou/-/[a-z0-9-]+-[1-9][0-9]{0,11}')
NOTICE_HEADING = re.compile(r'^\s*edital n[.º°o]*\s*([1-9]\d{0,3})\s*[-–—]\s*trt\s+10ª regiao,\s*de '
                            r'(\d{1,2}\s+de\s+[a-z]+\s+de\s+\d{4})\b', re.M)
GAZETTE_DATE = re.compile(r'diario oficial da uniao publicado em:\s*(\d{2}/\d{2}/\d{4})\s*[|]')
MAX_DOSSIERS = 8
MAX_NOTICES = 30


def _caption(node):
    return ' '.join(''.join(node['text']).split())


def _page(response):
    return {'url': response.url, 'sha256': digest(response.raw)}


def _gap(result, url, error, **scope):
    result['gaps'].append({'kind': KIND, 'url': url, 'reason': str(error)[:240], **scope})


def _exact(fetch, url, parent, **limits):
    response = fetch(url, parent=parent, **limits)
    if response.url != url or response.status != 200:
        raise SourceFailure('trt10_recruitment_response_unverified')
    return response


def _navigate(response, host, title, path, page, fetch):
    links = {_url(node, response.url) for node in read_archive_html(response).links
             if normalized(_caption(node)).lstrip('> ') == title}
    targets = set()
    for url in links:
        route = urlsplit(url)
        if route.hostname != host or route.path != path:
            continue
        if page is None and not route.query:
            targets.add(url)
        if page is not None:
            params = route.query.split('&')
            if len(params) == 2 and 'pagina=' + page in params and any(MENU.fullmatch(parameter) for parameter in params):
                targets.add(url)
    if len(targets) != 1:
        raise SourceFailure('trt10_recruitment_navigation_unverified')
    return _exact(fetch, targets.pop(), response.url)


def _content(response, predicate):
    reader = read_archive_html(response)
    headings = [node for node in reader.nodes if node['tag'] in ('h1', 'h2') and predicate(node)]
    if len(headings) != 1:
        raise SourceFailure('trt10_recruitment_heading_unverified')
    container = next((parent for parent in reversed(headings[0]['parents']) if parent['tag'] == 'div'), None)
    if container is None:
        raise SourceFailure('trt10_recruitment_content_unverified')
    return [node for node in reader.nodes if any(parent is container for parent in node['parents'])]


def _dossiers(response, host):
    content = _content(response, lambda node: normalized(_caption(node)) == 'concursos para servidor')
    records = []
    for node in content:
        if node['tag'] != 'a' or not (label := CAPTION_YEAR.fullmatch(normalized(_caption(node)))):
            continue
        url = _url(node, response.url)
        route = urlsplit(url)
        parts = DOSSIER.fullmatch(route.query.removeprefix('pagina='))
        if route.hostname != host or route.path != DOSSIERS or parts is None or not route.query.startswith('pagina='):
            raise SourceFailure('trt10_recruitment_dossier_link_unverified')
        years = [int(year) for year in label.groups()[1:] if year]
        if len(years) == 2 and years[1] != years[0] + 1:
            raise SourceFailure('trt10_recruitment_dossier_cohort_unverified')
        records.append({'url': url, 'title': _caption(node), 'cohort_years': years, 'slug': parts[1]})
    if not 1 <= len(records) <= MAX_DOSSIERS or len({row['url'] for row in records}) != len(records):
        raise SourceFailure('trt10_recruitment_dossier_count_unverified')
    return sorted(records, key=lambda record: record['cohort_years'], reverse=True)


def _sections(response):
    def identifies(node):
        return re.match(r'concursos? (?:publicos?$|(?:publico para )?analista\b)', normalized(_caption(node)))

    section, links = '', {}
    for node in _content(response, identifies):
        title = normalized(_caption(node))
        if node['tag'] in ('strong', 'b') and (heading := re.fullmatch(r'\d{1,2} - (.+)', title)):
            section = heading[1]
        if node['tag'] == 'a' and node['attrs'].get('href') and title:
            links.setdefault(section, []).append(node)
    return links


def _court_document(url, host, slug):
    parsed = urlsplit(url)
    if parsed.hostname != host:
        return False
    path = re.escape(DOSSIERS + slug + '/')
    return (re.fullmatch('/docsweb' + path + r'[^/]+[.]pdf', parsed.path, re.I) and not parsed.query
            or re.fullmatch(path + r'documento[.]php', parsed.path) and re.fullmatch(
                r'ano=\d{1,4}&sequencial=[1-9]\d{0,7}&id=[1-9]\d{0,9}', parsed.query))


def _court_notices(links, dossier, host, event, result):
    entries, ambiguous = {}, set()
    for node in links:
        title = _caption(node)
        match = NOTICE.fullmatch(normalized(title))
        if match is None:
            continue
        url = _url(node, dossier['url'])
        target = urlsplit(url)
        organizer_pdf = (event and not target.query and url.startswith(CDN + 'concursos/' + event + '/arquivos/')
                         and re.fullmatch(r'[^/]+[.]pdf', target.path.rsplit('/', 1)[-1], re.I))
        gazette = target.hostname == 'www.in.gov.br' and not target.query and DOU.fullmatch(target.path)
        if not (_court_document(url, host, dossier['slug']) or organizer_pdf or gazette):
            _gap(result, url, 'trt10_recruitment_notice_scope_unverified', stage='dossier_notice')
            continue
        key = (int(match[1]), match[2])
        if key in entries:
            ambiguous.add(key)
            _gap(result, url, 'trt10_recruitment_notice_number_ambiguous', stage='dossier_notice')
            continue
        entries[key] = {'number': key[0], 'title': title, 'url': url, 'listed_by': 'court', 'status': 'listed', **(
            {'number_year': int(key[1])} if key[1] else {})}
    if len(entries) > MAX_NOTICES:
        raise SourceFailure('trt10_recruitment_notice_budget')
    return [row for key, row in entries.items() if key not in ambiguous]


def _native(fetch, url, parent, deadline):
    response = _exact(fetch, url, parent, limit=8 * MIB)
    if response.headers.get('content-type', '').partition(';')[0].lower() != 'application/pdf':
        raise SourceFailure('trt10_recruitment_pdf_medium_unverified')
    pages = _pdf_text(response.raw, deadline)
    if not pages or not pages[0].strip():
        raise SourceFailure('trt10_recruitment_pdf_text_unavailable')
    return pages, {'document_sha256': digest(response.raw),
                   'text_sha256': retain(fetch.directory, '\f'.join(pages).encode())}


def _authorization(text, caption, court_key):
    if normalized(caption) == 'ato autorizador do concurso':
        certificate = re.search(r'^\s*certidao de julgamento\s*-\s*([1-9]\d{0,12})\s*$', text, re.M)
        process = re.search(r'\b(\d{7}-\d\d[.]\d{4}[.]5[.]\d\d[.]\d{4})\s*-\s*provimento de cargos', text)
        session = re.search(r'data da sessao:\s*(\d{2}/\d{2}/\d{4})', text)
        body = re.search(r'dispositivo:\s*(.*?)\spresentes:', text, re.S)
        if (not certificate or not process or not session or not body or authorization_kind(body[1]) != 'conduct'
                or not re.search(r'\bquadro de pessoal do ' + re.escape(court_key) + r'\b', body[1])):
            raise SourceFailure('trt10_recruitment_authorization_identity_unverified')
        return {'kind': 'authorizing_certificate', 'identifier': certificate[1], 'process': process[1],
                'decided_on': datetime.strptime(session[1], '%d/%m/%Y').date().isoformat()}
    serial = re.search(r'\bresolucao administrativa n[º°.]?\s*([1-9]\d{0,4}/\d{4})', normalized(caption))
    if serial is None or not re.search(r'\bresolucao administrativa n[º°.]?\s*' + re.escape(serial[1]), text):
        raise SourceFailure('trt10_recruitment_commission_identity_unverified')
    if not re.search(r'\bcomporem a comissao de concurso para provimento de cargos do quadro de pessoal do trt\b',
                     ' '.join(text.split())):
        raise SourceFailure('trt10_recruitment_commission_scope_unverified')
    process = re.search(r'\b\d{7}-\d\d[.]\d{4}[.]5[.]\d\d[.]\d{4}\b', text)
    return {'kind': 'commission_resolution', 'identifier': serial[1], **({'process': process[0]} if process else {})}


def _acts(sections, dossier, host, court_key, fetch, deadline, result):
    records = []
    for node in sections.get('autorizacao do concurso e constituicao da comissao', ()):
        url, title = _url(node, dossier['url']), _caption(node)
        record = {'url': url, 'title': title, 'status': 'listed'}
        row = next((parent for parent in reversed(node['parents']) if parent['tag'] == 'li'), None)
        try:
            if not _court_document(url, host, dossier['slug']):
                raise SourceFailure('trt10_recruitment_act_scope_unverified')
            if row is not None and (stamp := re.match(r'^(\d{2}/\d{2}/\d{4})\s+-\s+', _caption(row))):
                record['court_listed_on'] = datetime.strptime(stamp[1], '%d/%m/%Y').date().isoformat()
            pages, proof = _native(fetch, url, dossier['url'], deadline)
            text = '\n'.join(normalized(line) for line in pages[0].splitlines())
            record.update(_authorization(text, title, court_key), **proof, status='authenticated_copy')
        except (ValueError, OSError) as error:
            _gap(result, url, error, stage='dossier_act')
        records.append(record)
    return records


def _notice_identity(text, record, issuer, *, header_required=True):
    lines = '\n'.join(normalized(line) for line in text[:7500].splitlines())
    match = NOTICE_HEADING.search(lines)
    flat = ' '.join(lines.split())
    if (match is None or int(match[1]) != record['number'] or
            (header_required and normalized(issuer) not in flat[:1500])):
        raise SourceFailure('trt10_recruitment_notice_identity_unverified')
    signed, = dates(match[2])
    if record.get('number_year') is not None and int(signed[:4]) != int(record['number_year']):
        raise SourceFailure('trt10_recruitment_notice_identity_unverified')
    stages = (('abertura do concurso', 'opening'), ('retificacao', 'amendment'),
              ('convocacao', 'call'), ('resultado', 'result'), ('reabertura', 'appeal'))
    label = NOTICE.fullmatch(normalized(record['title']))[3]
    stage = 'opening' if label == 'abertura' else next((kind for prefix, kind in stages if label.startswith(prefix)), 'notice')
    # A docket caption is a discovery aid. A verified document can still have an unverified purpose.
    if stage not in ('opening', 'notice'):
        operative = flat[len(' '.join(lines[:match.end()].split())):]
        patterns = {'amendment': r'\b(?:retifica|torna publica a retificacao)\b',
                    'call': r'\b(?:convoca|torna publica a convocacao)\b',
                    'result': r'\b(?:divulga|torna publico) o resultado\b',
                    'appeal': r'\b(?:reabre|torna publica a reabertura)\b'}
        if not re.search(patterns[stage], operative[:1300]):
            stage = 'notice'
    return signed, stage, flat


def _allocation(pages):
    document = '\n'.join(pages)
    roles = document.partition('2 DOS CARGOS')[2].partition('3 DOS REQUISITOS')[0]
    titles = {}
    for number, title in re.findall(
            r'^CARGO (\d{1,3}): ([^:]{1,500}?(?:[:][^:]{1,500}?){0,2})\s*^REQUISITOS?:', roles, re.M):
        if int(number) in titles:
            raise SourceFailure('trt10_recruitment_opening_allocations_unverified')
        titles[int(number)] = ' '.join(title.split())
    table = document.partition('4 DAS VAGAS')[2].partition('4.2 O provimento')[0]
    table = '\n'.join(normalized(line) for line in table.splitlines())
    if '* cadastro de reserva.' not in table.splitlines():
        raise SourceFailure('trt10_recruitment_reserve_legend_unverified')
    rows = list(re.finditer(r'(?m)^cargo (\d{1,3}):\s*', table))
    allocation = re.compile(r'\b(distrito federal|tocantins) (\d+|\*) (\d+|\*) (\d+|\*) (\d+|\*)')
    legend = '* cadastro de reserva.'
    output = []
    for index, match in enumerate(rows):
        number = int(match[1])
        end = rows[index + 1].start() if index + 1 < len(rows) else len(table)
        block = table[match.end():end]
        # The location columns can interrupt the wrapped title in the PDF layout stream.
        printed = allocation.sub('', block).strip().removesuffix(legend)
        full = normalized(titles.get(number, ''))
        heading = lambda value: re.sub(r'\s*[-–—:]\s*', ' - ', ' '.join(value.split()))
        if heading(printed) != heading(full):
            raise SourceFailure('trt10_recruitment_opening_allocations_unverified')
        for area, *slots in allocation.findall(block):
            output.append({'cargo': number, 'title': titles.get(number), 'uf': 'DF' if area == 'distrito federal' else 'TO',
                           'original_allocation': 'reserve_only' if slots == ['*'] * 4 else 'vacancies_listed'})
    if not output or {row['cargo'] for row in output if row['title']} != {int(match[1]) for match in rows}:
        raise SourceFailure('trt10_recruitment_opening_allocations_unverified')
    return output


def _capture_notice(fetch, record, parent, issuer, deadline):
    url = record['url']
    host = urlsplit(url).hostname
    if host != 'www.in.gov.br':
        if host == urlsplit(CDN).hostname:
            fetch.hosts = fetch.hosts | {host}
        pages, proof = _native(fetch, url, parent, deadline)
        signed, stage, head = _notice_identity(pages[0], record, issuer)
        if stamp := GAZETTE_DATE.search(head):
            day, = dates(stamp[1])
            if day < signed:
                raise SourceFailure('trt10_recruitment_gazette_date_unverified')
            proof.update(published_on=day, date_origin='printed_dou_publication')
        if stage == 'opening':
            if 'torna publica a realizacao de concurso publico' not in head or 'executado pelo centro brasileiro de pesquisa' not in head:
                raise SourceFailure('trt10_recruitment_opening_scope_unverified')
            proof['opening_allocations'] = _allocation(pages)
    else:
        fetch.hosts = fetch.hosts | {'www.in.gov.br'}
        publication = _exact(fetch, url, parent, timeout=8)
        info, text, _ = _Article(publication.raw).read()
        if normalized(info[4]) != normalized('Poder Judiciário/' + issuer) or info[2] != '3':
            raise SourceFailure('trt10_recruitment_gazette_issuer_unverified')
        signed, stage, _ = _notice_identity(text, record, issuer, header_required=False)
        day, = dates(info[0])
        if day < signed:
            raise SourceFailure('trt10_recruitment_gazette_date_unverified')
        proof = {'document_sha256': digest(publication.raw), 'published_on': day, 'date_origin': 'dou_article_details'}
    return {'signed_on': signed, 'document_stage': stage, **proof, 'status': 'authenticated_copy'}


def _check_notice(record, listing, dossier, fetch, issuer, window, deadline, result):
    try:
        record.update(_capture_notice(fetch, record, listing, issuer, deadline))
        day = record.get('published_on')
        if day and window[0] <= date.fromisoformat(day) <= window[1]:
            result['publications'].append({'kind': 'institution_archive_lead', 'date': day, 'title': record['title'],
                                           'url': record['url'], 'listing_url': listing, 'contest_url': dossier,
                                           'date_origin': record['date_origin'], 'document_sha256': record['document_sha256']})
    except (ValueError, OSError) as error:
        _gap(result, record['url'], error, stage='dossier_notice')


def _event_link(links, dossier):
    targets = {_url(node, dossier['url']) for node in links
               if 'cebraspe' in normalized(_caption(node)) and not NOTICE.fullmatch(normalized(_caption(node)))}
    if not targets:
        return None
    if len(targets) != 1:
        raise SourceFailure('trt10_recruitment_organizer_link_ambiguous')
    target, = targets
    route = urlsplit(target)
    if route.hostname != EVENT_HOST or route.query or not EVENT.fullmatch(route.path):
        raise SourceFailure('trt10_recruitment_organizer_link_unverified')
    return target


def _merge_notices(records, organizer, parent):
    openings = [row for row in organizer if row['label'] == 'abertura']
    if len(openings) != 1 or not any(row['number'] == openings[0]['number'] for row in records):
        raise SourceFailure('trt10_recruitment_original_opening_unverified')
    by_url = {row['url']: row for row in organizer}
    for row in records:
        if row['url'] in by_url:
            row['organizer_file_date'] = by_url[row['url']]['organizer_file_date']
    court_numbers = {row['number'] for row in records}
    extras = [row for row in organizer if row['number'] not in court_numbers]
    if len({row['number'] for row in extras}) != len(extras) or len(extras) + len(records) >= MAX_NOTICES:
        raise SourceFailure('trt10_recruitment_organizer_notice_inventory_unverified')
    return [dict(row, listed_by='organizer', listing_url=parent, status='listed') for row in openings + extras]


def _calls(sections, dossier, host):
    for heading, nodes in sections.items():
        if not heading.startswith('quadros e listas de nomeados'):
            continue
        for node in nodes:
            title = _caption(node)
            if not normalized(title).startswith('quadro de convocados - '):
                continue
            target = _url(node, dossier['url'])
            if not _court_document(target, host, dossier['slug']):
                raise SourceFailure('trt10_recruitment_call_scope_unverified')
            yield {'kind': 'historical_call_list', 'title': title, 'url': target}


def _dossier(response, record, host, profile, fetch, deadline, window, result):
    prior_gaps = len(result['gaps'])
    sections = _sections(response)
    links = sections.get('editais e comunicados', sections.get('editais', ()))
    try:
        event = _event_link(links, record)
    except SourceFailure as error:
        _gap(result, response.url, error, stage='organizer')
        event = None
    slug = EVENT.fullmatch(urlsplit(event).path)[1] if event else None
    notices = _court_notices(links, record, host, slug, result)
    coverage = {'kind': KIND, 'status': 'observed', 'url': response.url, 'title': record['title'],
                'cohort_years': record['cohort_years'], 'pages': [_page(response)],
                'notices': notices, 'acts': [], 'calls': list(_calls(sections, record, host)),
                'registration': {'status': 'unverified'},
                'homologation_listed': any(heading.startswith('homologacao') and rows for heading, rows in sections.items())}
    result['archive_coverage'].append(coverage)
    coverage['acts'] = _acts(sections, record, host, profile['court_key'], fetch, deadline, result)
    if event:
        try:
            pages, registration, organizer = organizer_event(fetch, event, response.url, profile['institution_name'])
            coverage['pages'].extend(pages)
            coverage['registration'] = registration
            additional = _merge_notices(notices, organizer, pages[-1]['url'])
            notices.extend(additional)
        except (ValueError, OSError) as error:
            _gap(result, event, error, stage='organizer')
    elif not notices and max(record['cohort_years']) >= window[0].year:
        _gap(result, response.url, 'trt10_recruitment_dated_notices_unqualified', stage='dossier_notice')
    for notice in notices:
        _check_notice(notice, notice.get('listing_url', response.url), record['url'], fetch,
                      profile['institution_name'], window, deadline, result)
    openings = [item for item in notices if item.get('document_stage') == 'opening']
    if len({item['signed_on'] for item in openings}) > 1:
        _gap(result, response.url, 'trt10_recruitment_opening_copy_disagreement', stage='dossier_notice')
    if len(result['gaps']) > prior_gaps:
        coverage['status'] = 'partial'


def scan_trt10_recruitment(home, window, fetch, profile, deadline, result):
    """Follow the court's public staff archive and retain bounded dossier and organizer evidence."""
    host = urlsplit(home.url).hostname
    parent = home
    pages = []
    for title, path, page in (('transparencia', '/transparencia/', None),
                              ('concursos publicos', '/institucional/', 'concursos.php'),
                              ('concurso para servidor', '/institucional/', 'concursos/concurso_servidores.php')):
        parent = _navigate(parent, host, title, path, page, fetch)
        pages.append(_page(parent))
    records = _dossiers(parent, host)
    result['archive_coverage'].append({'kind': KIND, 'status': 'observed', 'url': parent.url,
                                       'pages': pages, 'dossier_urls': [record['url'] for record in records]})
    for record in records:
        try:
            response = _exact(fetch, record['url'], parent.url)
            _dossier(response, record, host, profile, fetch, deadline, window, result)
        except (ValueError, OSError) as error:
            _gap(result, record['url'], error, stage='dossier')
    _gap(result, parent.url, 'trt10_recruitment_publication_window_unqualified', stage='date_range',
         window=[day.isoformat() for day in window])
