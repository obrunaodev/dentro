"""Read the PBH portal's formal concurso and seleção publication indexes."""
from datetime import date
import re
import time
from urllib.parse import urlencode, urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import digest
from rebuild.listings.range_archive import _by_row, _nav_target, _nodes, _selector, _url, read_archive_html
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_http import MIB, SourceFailure


HOME = 'https://prefeitura.pbh.gov.br/'
ARCHIVE = HOME + 'oportunidades-de-trabalho'
NAVIGATION = tuple(HOME + path for path in (
    'planejamento', 'planejamento/gestao-de-pessoas',
    'planejamento/gestao-de-pessoas/recrutamento-selecao',
    'planejamento/gestao-de-pessoas/recrutamento-selecao/concursos-publicos',
)) + (ARCHIVE,)
MODALITIES = ('Concurso Público', 'Seleção Pública')
MODE = 'field_modalidade_value'
STATUS = 'field_situacao_processo_seletivo_value'
ORGAN = 'filtro_orgao'
MIN_DATE = 'field_data_de_publicacao_value[min]'
MAX_DATE = 'field_data_de_publicacao_value[max]'
COMPANY_ROUTES = {'belotur', 'bhtrans', 'pbh-ativos', 'prodabel', 'urbel'}
DETAIL = re.compile(r'/([a-z0-9-]+)(?:/[a-z0-9-]+)*/oportunidades-de-trabalho/[a-z0-9-]+')
STAMP = re.compile(r'([0-9]{2})/([0-9]{2})/([0-9]{4})')
DOM_ACT = re.compile(r'https://dom-web\.pbh\.gov\.br/visualizacao/ato/[1-9][0-9]{0,12}')
PORTAL_PDF = re.compile(re.escape(HOME) + r'sites/default/files/(?:[\w-][\w.-]*/)*[\w-][\w.-]*\.pdf', re.ASCII)
TAXONOMY = re.compile(r'/taxonomy/term/[0-9]+')


def _children(reader, selector, parent=None):
    return _nodes(reader, _selector(selector), parent)


def _one(rows, reason):
    if len(rows) != 1:
        raise SourceFailure(reason)
    return rows[0]


def _text(node):
    return ' '.join(''.join(node['text']).split())


def _form(reader, view, mode, start, end, status='All', issuer='All'):
    form = _one(_children(reader, 'form.views-exposed-form', view), 'pbh_recruitment_form_missing')
    if form['attrs'].get('action') != '/oportunidades-de-trabalho' or form['attrs'].get('method') != 'get':
        raise SourceFailure('pbh_recruitment_form_unrecognized')
    selects = _children(reader, 'select', form)
    for name, value in ((MODE, mode), (ORGAN, issuer), (STATUS, status)):
        select = _one([node for node in selects if node['attrs'].get('name') == name], 'pbh_recruitment_filter_missing')
        selected = _one(_children(reader, 'option[selected]', select), 'pbh_recruitment_filter_unacknowledged')
        if selected['attrs'].get('value') != value:
            raise SourceFailure('pbh_recruitment_filter_unacknowledged')
        if name == MODE and not set(MODALITIES) <= {n['attrs'].get('value') for n in _children(reader, 'option', select)}:
            raise SourceFailure('pbh_recruitment_modalities_missing')
    for name, value in ((MIN_DATE, start), (MAX_DATE, end)):
        field = _one([node for node in _children(reader, 'input[type=date]', form)
                      if node['attrs'].get('name') == name], 'pbh_recruitment_date_filter_missing')
        if field['attrs'].get('value') != value:
            raise SourceFailure('pbh_recruitment_filter_unacknowledged')


def _detail_links(reader, content, url, mode):
    links = {}
    for link in _children(reader, 'a[href]', content):
        target = _url(link, url)
        route = urlsplit(target)
        match = DETAIL.fullmatch(route.path)
        if (target.startswith(HOME) and not route.query and match and
                normalized(_text(link)).endswith(normalized(mode)) and target not in links):
            links[target] = (match[1], _text(link))
        else:
            raise SourceFailure('pbh_recruitment_detail_link_unqualified')
    return links


def _index(response, mode, start='', end='', *, status='All', issuer='All'):
    reader = read_archive_html(response)
    view = _one(_children(reader, 'div.view-display-id-page_8'), 'pbh_recruitment_view_missing')
    if 'view-id-programas_e_projetos' not in view['attrs'].get('class', '').split():
        raise SourceFailure('pbh_recruitment_view_unrecognized')
    _form(reader, view, mode, start, end, status, issuer)
    if mode == 'All':
        return {}
    content = _children(reader, 'div.view-content', view)
    empty = _children(reader, 'div.view-empty', view)
    footer = _children(reader, 'div.view-footer', view)
    if len(empty) == 1 and not content and not footer and _text(empty[0]) == 'Não há resultado para a pesquisa.':
        return {}
    if empty or _children(reader, 'a[rel=next]', view) or _children(reader, 'ul.pager', view):
        raise SourceFailure('pbh_recruitment_index_incomplete')
    links = _detail_links(reader, _one(content, 'pbh_recruitment_index_unrecognized'), response.url, mode)
    count = re.fullmatch(r'Nº de Publicações: ([0-9]+)', _text(_one(footer, 'pbh_recruitment_count_missing')))
    if not count or int(count[1]) != len(links) or not links:
        raise SourceFailure('pbh_recruitment_index_incomplete')
    return links


def _stamp(text):
    match = STAMP.fullmatch(text)
    if not match:
        raise SourceFailure('pbh_recruitment_publication_date_invalid')
    day, month, year = map(int, match.groups())
    return date(year, month, day)


def _attachment_rows(reader):
    field = _one(_children(reader, 'div.views-field-field-historico-da-licitacao'), 'pbh_recruitment_attachment_field_missing')
    table = _one(_children(reader, 'table[data-striping]', field), 'pbh_recruitment_attachment_table_missing')
    header = [_text(node) for node in _children(reader, 'th', table)]
    if header != ['Título', 'Link', 'Arquivo', 'Data']:
        raise SourceFailure('pbh_recruitment_attachment_columns_unrecognized')
    rows = _children(reader, 'tr', table)
    cells = {id(row): [] for row in rows}
    for node in _children(reader, 'td', table):
        if node['parents'][-1]['tag'] != 'tr' or id(node['parents'][-1]) not in cells:
            raise SourceFailure('pbh_recruitment_attachment_row_unrecognized')
        cells[id(node['parents'][-1])].append(node)
    return [cells[id(row)] for row in rows if cells[id(row)]]


def _act_links(nodes):
    links = [node['attrs'].get('href', '') for node in nodes
             if not TAXONOMY.fullmatch(node['attrs'].get('href', ''))]
    if sum(bool(DOM_ACT.fullmatch(href)) for href in links) != 1:
        return None
    if any(not (DOM_ACT.fullmatch(href) or PORTAL_PDF.fullmatch(href)) for href in links):
        return None
    return tuple(sorted(set(links)))


def _candidate_form(fetch, response, title, anchors):
    if normalized(title) not in ('declaracao para exame medico', 'declaracao para exame medico admissional'):
        return None
    urls = [node['attrs'].get('href', '') for node in anchors
            if not TAXONOMY.fullmatch(node['attrs'].get('href', ''))]
    if len(urls) != 1 or not PORTAL_PDF.fullmatch(urls[0]):
        return None
    try:
        pdf = fetch(urls[0], parent=response.url, limit=MIB)
        if pdf.url != urls[0] or pdf.headers.get('content-type', '').partition(';')[0].lower() != 'application/pdf':
            return None
        pages = _pdf_text(pdf.raw, min(fetch.deadline, time.monotonic() + 8))
    except (ValueError, OSError) as error:
        return {'gap': str(error)[:240], 'url': urls[0]}
    if not _blank_medical_form(pages):
        return None
    return {'kind': 'blank_candidate_form', 'title': title, 'url': pdf.url, 'sha256': digest(pdf.raw)}


def _blank_medical_form(pages):
    if not 1 <= len(pages) <= 12:
        return False
    first, last = normalized(pages[0]), normalized(pages[-1])
    return ('declaracao para exame medico admissional' in first
            and 'devera rubricar todas as folhas e assinar' in first and first.count('____') >= 3
            and 'assinatura do(a) candidato(a)' in last and 'preenchimento desta declaracao' in last)


def _attachments(reader, response, mode, issuer, window, *, supporting=None):
    rows, leads, dates, undated = _attachment_rows(reader), {}, {}, []
    if not rows:
        raise SourceFailure('pbh_recruitment_attachment_inventory_empty')
    link_cells = [cell for cells in rows for cell in cells[1:3]]
    by_cell = _by_row(reader, _selector('a'), link_cells)
    for cells in rows:
        if len(cells) != 4 or not _text(cells[0]):
            raise SourceFailure('pbh_recruitment_attachment_row_unrecognized')
        anchors = [node for cell in cells[1:3] for node in by_cell[id(cell)]]
        act_links = _act_links(anchors)
        title = _text(cells[0])[:500]
        try:
            stamp = _stamp(_text(cells[-1]))
        except ValueError:
            if supporting and _text(cells[-1]) == 'nenhum' and supporting(title, anchors):
                continue
            undated.append(act_links)
            continue
        if act_links:
            dates.setdefault(act_links, set()).add(stamp)
        if not window[0] <= stamp <= window[1]:
            continue
        # Icon taxonomy links are metadata. Keep the detail page as the source for the row's date.
        links = tuple(sorted({_url(node, response.url) for node in anchors
                              if '_blank' in node['attrs'].get('target', '').split()}))
        leads[stamp, title, links] = {'kind': 'institution_archive_lead', 'url': response.url,
            'listing_url': response.url, 'title': title, 'date': stamp.isoformat(), 'provider_id': None,
            'date_origin': 'pbh_attachment_table', 'modality': mode, 'issuer_route': issuer,
            'attachment_urls': list(links)}
    # The same official act and complete link set can recur under a second undated caption.
    aliases = sum(len(dates.get(links, ())) == 1 for links in undated)
    return len(rows), len(undated) - aliases, aliases, list(leads.values())


def _get(fetch, url, parent):
    response = fetch(url, parent=parent)
    if response.url != url:
        raise SourceFailure('pbh_recruitment_unexpected_redirect')
    return response


def _query(fetch, mode, window=None, *, issuer='All'):
    start, end = (day.isoformat() for day in window) if window else ('', '')
    parameters = {MODE: mode}
    if window:
        parameters.update({MIN_DATE: start, MAX_DATE: end})
    if issuer != 'All':
        parameters[ORGAN] = issuer
    response = _get(fetch, ARCHIVE + '?' + urlencode(parameters), ARCHIVE)
    return response, _index(response, mode, start, end, issuer=issuer)


def _detail_date(reader, mode):
    fields = [_text(node) for node in _children(reader, 'span.lbl-licitacao')]
    if [field for field in fields if field.startswith('MODALIDADE:')] != ['MODALIDADE: ' + mode]:
        raise SourceFailure('pbh_recruitment_detail_modality_mismatch')
    published = _one([field.removeprefix('DATA DA PUBLICAÇÃO: ') for field in fields
                      if field.startswith('DATA DA PUBLICAÇÃO: ')], 'pbh_recruitment_detail_date_missing')
    return fields, _stamp(published)


def _detail(fetch, url, index, mode, issuer, window, *, supporting_forms=False, current_registration=False):
    response = _get(fetch, url, index)
    reader = read_archive_html(response)
    fields, published = _detail_date(reader, mode)
    detail = {'url': url, 'sha256': digest(response.raw), 'publication_date': published}
    if current_registration:
        periods = [field.removeprefix('PERÍODO DA INSCRIÇÃO: ') for field in fields
                   if field.startswith('PERÍODO DA INSCRIÇÃO: ')]
        if len(periods) == 1:
            match = re.fullmatch(r'(\d{2}/\d{2}/\d{4}) até (\d{2}/\d{2}/\d{4})', periods[0])
            if match:
                first, last = map(_stamp, match.groups())
                if first <= last:
                    detail['registration_period'] = [first.isoformat(), last.isoformat()]
    forms, failures = [], []
    attempts = 0

    def supporting(title, anchors):
        nonlocal attempts
        if attempts >= 2 or normalized(title) not in ('declaracao para exame medico', 'declaracao para exame medico admissional'):
            return False
        attempts += 1
        result = _candidate_form(fetch, response, title, anchors)
        if result and 'gap' in result:
            failures.append(result)
        elif result:
            forms.append(result)
            return True
        return False

    # The date-filtered index and detail stamp can confirm an opening even if its separate table breaks.
    try:
        count, undated, aliases, leads = _attachments(reader, response, mode, issuer, window,
                                                       supporting=supporting if supporting_forms else None)
    except ValueError as error:
        detail['attachment_error'] = str(error)[:240]
        return detail, []
    if forms:
        detail['supporting_forms'] = forms
    if failures:
        detail['supporting_form_gaps'] = failures
    return dict(detail, attachment_rows=count, undated_attachments=undated, undated_aliases=aliases), leads


def _mode(fetch, mode, window, coverage, publications, gaps):
    bounded, dated = _query(fetch, mode, window)
    roster, entries = _query(fetch, mode)
    coverage.update(query={'url': bounded.url, 'sha256': digest(bounded.raw), 'result_count': len(dated)},
                    roster={'url': roster.url, 'sha256': digest(roster.raw), 'result_count': len(entries)},
                    listing_urls=[bounded.url, roster.url],
                    listed_company_urls=[url for url, (issuer, _) in entries.items() if issuer in COMPANY_ROUTES])
    if not set(dated) <= set(entries):
        raise SourceFailure('pbh_recruitment_date_query_outside_roster')
    # Verify in-window openings before walking the full roster for later acts on older notices.
    for url in dict.fromkeys((*dated, *entries)):
        issuer, title = entries[url]
        try:
            detail, leads = _detail(fetch, url, roster.url, mode, issuer, window, supporting_forms=True)
            stamp = detail['publication_date']
            if (url in dated) != (window[0] <= stamp <= window[1]):
                raise SourceFailure('pbh_recruitment_date_query_detail_disagreement')
        except ValueError as error:
            gaps.append({'url': url, 'reason': str(error)[:240], 'scope': 'detail'})
            continue
        coverage['pages'].append(dict(detail, publication_date=stamp.isoformat(), issuer_route=issuer))
        if 'attachment_error' in detail:
            gaps.append({'url': url, 'reason': detail['attachment_error'], 'scope': 'attachments'})
        if detail.get('undated_attachments'):
            gaps.append({'url': url, 'reason': 'pbh_recruitment_attachment_date_unavailable',
                         'scope': 'detail', 'undated_attachments': detail['undated_attachments']})
        publications.extend(leads)
        if url in dated:
            publications.append({'kind': 'institution_archive_lead', 'url': url, 'listing_url': bounded.url,
                                 'title': title[:500], 'date': stamp.isoformat(), 'provider_id': None,
                                 'date_origin': 'pbh_edital_publication_date', 'modality': mode, 'issuer_route': issuer})


def scan_pbh_recruitment(root, window, fetch, profile):
    """Read exact edital date queries and dated attachments on every listed executive detail."""
    if root != HOME or urlsplit(ARCHIVE).hostname not in profile['hosts']:
        raise SourceFailure('pbh_recruitment_root_unqualified')
    response = fetch(root)
    _nav_target(response, ARCHIVE)
    for step in NAVIGATION:
        response = _get(fetch, _nav_target(response, step), response.url)
    _index(response, 'All')
    coverage, publications = [], []
    # The portal can list individual companies even though it disclaims complete company coverage.
    gaps = [{'url': ARCHIVE, 'reason': 'pbh_recruitment_retention_and_other_channels_unverified'}]
    for key, mode in zip(('concurso', 'selecao'), MODALITIES):
        state = {'id': f'pbh-executive-{key}', 'kind': 'pbh-recruitment', 'modality': mode,
                 'url': ARCHIVE, 'state': 'blocked', 'pages': [],
                 'scope': 'Formal executive recruitment listings and attachments visible on the PBH portal'}
        coverage.append(state)
        previous = len(gaps)
        try:
            _mode(fetch, mode, window, state, publications, gaps)
        except ValueError as error:
            gaps.append({'url': ARCHIVE, 'reason': str(error)[:240], 'scope': mode})
        state['state'] = 'observed' if len(gaps) == previous else ('partial' if state['pages'] else 'blocked')
    return {'editions': [], 'publications': publications, 'gaps': gaps, 'archive_coverage': coverage}
