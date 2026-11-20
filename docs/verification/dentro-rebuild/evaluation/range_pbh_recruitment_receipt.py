"""Check the PBH recruitment receipt against retained forms, rows, and navigation."""
from datetime import date
import re
import unicodedata
from urllib.parse import parse_qs, urlsplit

from range_supplement_receipt import _Markup, _linked_url, _require


HOME = 'https://prefeitura.pbh.gov.br/'
INDEX = HOME + 'oportunidades-de-trabalho'
RECRUITMENT = HOME + 'planejamento/gestao-de-pessoas/recrutamento-selecao'
MODES = {'pbh-executive-concurso': 'Concurso Público', 'pbh-executive-selecao': 'Seleção Pública'}
COMPANIES = {'belotur', 'bhtrans', 'pbh-ativos', 'prodabel', 'urbel'}
MODE = 'field_modalidade_value'
ISSUER = 'filtro_orgao'
DATE_FIELDS = [f'field_data_de_publicacao_value[{edge}]' for edge in ('min', 'max')]
ACT = r'https://dom-web[.]pbh[.]gov[.]br/visualizacao/ato/[1-9][0-9]{0,12}'
PDF = re.escape(HOME) + r'sites/default/files/(?:[a-zA-Z0-9_-][a-zA-Z0-9_.-]*/)*[a-zA-Z0-9_-][a-zA-Z0-9_.-]*[.]pdf'
TAXONOMY = r'/taxonomy/term/[0-9]+'


def _markup(url, parent, receipts, bodies, *, sha=None):
    _require(url in receipts and receipts[url][0] == parent and (sha is None or receipts[url][1] == sha),
             'PBH archive receipt has an unexpected URL, parent, or digest')
    return _Markup(bodies.read(receipts[url][1]))


def _classed(markup, value, inside=None):
    return [node for node in markup.find(inside=inside) if 'class' not in markup.tags[node][4]
            and value in (markup.attr(node, 'class') or '').split()]


def _navigation(receipts, bodies):
    home = _markup(HOME, None, receipts, bodies)
    _require(INDEX in {_linked_url(home.attr(node, 'href'), HOME) for node in home.find('a')},
             'PBH homepage has no recruitment index link')
    urls = (HOME, HOME + 'planejamento', HOME + 'planejamento/gestao-de-pessoas', RECRUITMENT,
            RECRUITMENT + '/concursos-publicos', INDEX)
    for parent, url in zip(urls, urls[1:]):
        prior = _Markup(bodies.read(receipts[parent][1]))
        _require(url in {_linked_url(prior.attr(node, 'href'), parent) for node in prior.find('a')},
                 'PBH recruitment navigation link is missing')
        _markup(url, parent, receipts, bodies)


def _inventory(claim, mode, window, receipts, bodies, *, issuer='All'):
    url = claim['url']
    filters = {MODE: [mode]} | ({field: [stamp] for field, stamp in zip(DATE_FIELDS, window)} if window else {})
    if issuer != 'All':
        filters[ISSUER] = [issuer]
    _require(url.partition('?')[0] == INDEX and parse_qs(urlsplit(url).query) == filters,
             'PBH recruitment filter URL differs from its scope')
    markup = _markup(url, INDEX, receipts, bodies, sha=claim['sha256'])
    view, = _classed(markup, 'view-display-id-page_8')
    form = markup.one('form', inside=view, action='/oportunidades-de-trabalho', method='get')
    for key, value in ((MODE, mode), (ISSUER, issuer), ('field_situacao_processo_seletivo_value', 'All')):
        select, = [n for n in markup.find('select', inside=form) if markup.attr(n, 'name') == key]
        selected = [n for n in markup.find('option', inside=select) if 'selected' in markup.tags[n][1]]
        _require(len(selected) == 1 and markup.attr(selected[0], 'value') == value, 'PBH filter selection mismatch')
    for field, value in zip(DATE_FIELDS, window or ('', '')):
        node, = [n for n in markup.find('input', inside=form, type='date') if markup.attr(n, 'name') == field]
        _require(markup.attr(node, 'value') == value, 'PBH date filter did not echo the date')
    empty = _classed(markup, 'view-empty', view)
    content = _classed(markup, 'view-content', view)
    footers = _classed(markup, 'view-footer', view)
    if len(empty) == 1 and not content and not footers:
        _require(markup.text(empty[0]) == 'Não há resultado para a pesquisa.' and claim['result_count'] == 0,
                 'PBH empty inventory is unqualified')
        return {}
    _require(not empty and len(content) == len(footers) == 1 and not markup.find('a', inside=view, rel='next')
             and not _classed(markup, 'pager', view), 'PBH inventory page boundaries are unverified')
    rows = {}
    for node in markup.find('a', inside=content[0]):
        ref = _linked_url(markup.attr(node, 'href'), INDEX)
        caption = markup.text(node)
        _require(ref and re.fullmatch(re.escape(HOME) + r'[a-z0-9-]+(?:/[a-z0-9-]+)*/oportunidades-de-trabalho/[a-z0-9-]+', ref)
                 and ref not in rows and caption.endswith(mode), 'Invalid PBH recruitment detail link')
        rows[ref] = caption[:500]
    _require(markup.text(footers[0]).replace('\u00a0', ' ') == f'Nº de Publicações: {len(rows)}'
             and len(rows) == claim['result_count'] and rows, 'PBH recruitment inventory count differs')
    return rows


def _stamp(value):
    if not re.fullmatch(r'\d{2}/\d{2}/\d{4}', value):
        return None
    try:
        return date.fromisoformat('-'.join(reversed(value.split('/')))).isoformat()
    except ValueError:
        return None


def _same_act_key(markup, refs):
    if any('href' in markup.tags[link][4] for link in refs):
        return None
    labels = [markup.attr(link, 'href') or '' for link in refs]
    hrefs = [href for href in labels if not re.fullmatch(TAXONOMY, href)]
    if sum(re.fullmatch(ACT, href) is not None for href in hrefs) != 1:
        return None
    return frozenset(hrefs) if all(re.fullmatch(f'{ACT}|{PDF}', href) for href in hrefs) else None


def _attachment_rows(markup, url, window, *, aliases):
    field, = _classed(markup, 'views-field-field-historico-da-licitacao')
    table = markup.one('table', inside=field, **{'data-striping': '1'})
    _require([markup.text(node) for node in markup.find('th', inside=table)] == ['Título', 'Link', 'Arquivo', 'Data'],
             'PBH attachment table has unexpected columns')
    count, undated, by_date, attachments = 0, [], {}, set()
    anchors = {}
    for link in markup.find('a', inside=table):
        owner = next((tag for tag in reversed(markup.tags[link][3]) if markup.tags[tag][0] == 'td'), None)
        anchors.setdefault(owner, []).append(link)
    for row in markup.find('tr', inside=table):
        cells = markup.find('td', inside=row)
        if not cells:
            continue
        _require(len(cells) == 4 and markup.text(cells[0]), 'Invalid PBH attachment row')
        count += 1
        stamp = _stamp(markup.text(cells[-1]))
        refs = [link for cell in cells[1:3] for link in anchors.get(cell, ())]
        key = _same_act_key(markup, refs) if aliases else None
        if stamp is None:
            undated.append(key)
        elif window[0] <= stamp <= window[1]:
            links = {_linked_url(markup.attr(link, 'href'), url) for link in refs
                     if 'target' not in markup.tags[link][4] and markup.attr(link, 'target') == '_blank'}
            _require(None not in links, 'Invalid PBH attachment URL')
            attachments.add((url, url, stamp, markup.text(cells[0])[:500], 'pbh_attachment_table', tuple(sorted(links))))
        if stamp and key:
            by_date.setdefault(key, set()).add(stamp)
    _require(count > 0, 'PBH attachment inventory is empty')
    matched = sum(len(by_date.get(key, ())) == 1 for key in undated)
    return count, len(undated) - matched, matched, attachments


def _rows(page, mode, window, gaps, receipts, bodies, parent):
    url = page['url']
    markup = _markup(url, parent, receipts, bodies, sha=page['sha256'])
    fields = [markup.text(node) for node in _classed(markup, 'lbl-licitacao')]
    _require([s for s in fields if s.startswith('MODALIDADE:')] == ['MODALIDADE: ' + mode]
             and [_stamp(s.removeprefix('DATA DA PUBLICAÇÃO: ')) for s in fields if s.startswith('DATA DA PUBLICAÇÃO: ')]
             == [page['publication_date']], 'PBH detail date or modality differs')
    try:
        count, undated, matched, attachments = _attachment_rows(markup, url, window, aliases='undated_aliases' in page)
    except ValueError:
        error = page.get('attachment_error')
        _require(error and any(g['url'] == url and g.get('scope') == 'attachments' and g['reason'] == error
                               for g in gaps), 'Unverified PBH attachment rows require a coverage gap')
        return set()
    _require('attachment_error' not in page and count == page['attachment_rows'] and undated == page['undated_attachments']
             and matched == page.get('undated_aliases', 0),
             'PBH attachment inventory counts differ from retained rows')
    if undated:
        _require(any(g['url'] == url and g.get('undated_attachments') == undated for g in gaps),
                 'PBH undated attachment rows require a coverage gap')
    return attachments


def _cohort(coverage, window, gaps, receipts, bodies):
    mode = MODES[coverage['id']]
    _require(coverage['modality'] == mode, 'PBH modality differs from coverage identity')
    dated = _inventory(coverage['query'], mode, window, receipts, bodies)
    roster = _inventory(coverage['roster'], mode, None, receipts, bodies)
    companies = {url for url in roster if urlsplit(url).path.split('/')[1] in COMPANIES}
    # Earlier receipts explicitly excluded companies. Their published claims still replay against the same bytes.
    company_key = 'listed_company_urls' if 'listed_company_urls' in coverage else 'excluded_company_urls'
    _require(dated.keys() <= roster.keys() and set(coverage[company_key]) == companies,
             'PBH roster or municipal company inventory differs')
    targets = roster.keys() - companies if company_key == 'excluded_company_urls' else roster.keys()
    pages = {p['url']: p for p in coverage['pages']}
    missing = targets - pages.keys()
    _require(len(pages) == len(coverage['pages']) and pages.keys() <= targets
             and all(any(gap['url'] == url for gap in gaps) for url in missing), 'PBH roster details missing without a gap')
    leads = set()
    for url, page in pages.items():
        _require(urlsplit(url).path.split('/')[1] == page['issuer_route'], 'PBH issuer route differs')
        _require((url in dated) == (window[0] <= page['publication_date'] <= window[1]), 'PBH dates contradict returned results')
        tags = mode, page['issuer_route']
        attachments = _rows(page, mode, window, gaps, receipts, bodies, coverage['roster']['url'])
        leads.update((*attachment, *tags) for attachment in attachments)
        if url in dated:
            leads.add((url, coverage['query']['url'], page['publication_date'], roster[url],
                       'pbh_edital_publication_date', (), *tags))
    uncertain = missing or any(page.get('undated_attachments') or page.get('attachment_error') for page in pages.values())
    state = ('partial' if pages else 'blocked') if uncertain else 'observed'
    _require(coverage['state'] == state,
             'PBH coverage state contradicts the retained inventory')
    return leads


def verify_pbh_recruitment(result, receipts, bodies):
    """Recompute scoped date results from saved publisher pages and match the receipt."""
    coverage = [c for c in result['archive_coverage'] if c.get('kind') == 'pbh-recruitment']
    _require(result['root_url'] == HOME and len(coverage) == len(MODES) and {c['id'] for c in coverage} == MODES.keys(),
             'Invalid PBH recruitment coverage identities')
    _require(any(g['reason'] == 'pbh_recruitment_retention_and_other_channels_unverified' for g in result['gaps']),
             'PBH recruitment claim omits retention and other channels gap')
    _navigation(receipts, bodies)
    wanted = set()
    for cohort in coverage:
        if 'query' not in cohort:
            _require(cohort['state'] == 'blocked' and not cohort['pages'] and
                     any(g.get('scope') == cohort['modality'] for g in result['gaps']), 'Incomplete PBH index has no gap')
            continue
        wanted.update(_cohort(cohort, result['window'], result['gaps'], receipts, bodies))
    actual = [(p['url'], p['listing_url'], p['date'], p['title'], p['date_origin'], tuple(p.get('attachment_urls', ())),
               p.get('modality'), p.get('issuer_route'))
              for p in result['publications'] if p.get('date_origin') in {'pbh_attachment_table', 'pbh_edital_publication_date'}
              and p.get('kind') == 'institution_archive_lead']
    modern = any('listed_company_urls' in cohort for cohort in coverage)
    _require(set(actual) == wanted and (not modern or len(actual) == len(wanted)),
             'Reported PBH archive leads differ from retained pages')


def _fold(value):
    return ''.join(letter for letter in unicodedata.normalize('NFD', value.casefold())
                   if unicodedata.category(letter) != 'Mn')


def _member_department(home, scope, name, coverage, receipts, bodies):
    root = _Markup(bodies.read(receipts[home][1]))
    direct = any(_linked_url(root.attr(node, 'href'), home) == INDEX
                 and _fold(root.text(node)) == 'oportunidades de trabalho' for node in root.find('a'))
    if not direct:
        _require(any(_linked_url(root.attr(node, 'href'), home) == HOME for node in root.find('a')),
                 'PBH member has no official municipal root link')
        municipality = _markup(HOME, home, receipts, bodies)
        _require(any(_linked_url(municipality.attr(node, 'href'), HOME) == INDEX for node in municipality.find('a')),
                 'PBH municipal root has no official recruitment archive link')
    baseline = _markup(INDEX, home if direct else HOME, receipts, bodies, sha=coverage['sha256'])
    view, = _classed(baseline, 'view-display-id-page_8')
    department, = [node for node in baseline.find('select', inside=view) if baseline.attr(node, 'name') == ISSUER]
    slug = urlsplit(scope).path.strip('/')
    titles = {_fold(name), _fold(name).removeprefix('secretaria municipal de '), slug.replace('-', ' ')}
    options = [(baseline.attr(node, 'value'), baseline.text(node)) for node in baseline.find('option', inside=department)
               if _fold(baseline.text(node)) in titles]
    _require(options == [(coverage['department_value'], coverage['department_label'])]
             and coverage['department_value'].isdecimal(), 'PBH member department differs from the publisher form')
    return slug


def _member_query(query, mode, issuer, slug, result, receipts, bodies):
    claim = dict(query, result_count=query['rows'])
    rows = _inventory(claim, mode, result['window'], receipts, bodies, issuer=issuer)
    verified, seen = [], set()
    for detail in query['details']:
        url, day = detail['url'], detail['date']
        markup = _markup(url, query['url'], receipts, bodies, sha=detail['sha256'])
        fields = [markup.text(node) for node in _classed(markup, 'lbl-licitacao')]
        _require(url in rows and url not in seen and urlsplit(url).path.split('/')[1] == slug
                 and result['window'][0] <= day <= result['window'][1]
                 and [s for s in fields if s.startswith('MODALIDADE:')] == ['MODALIDADE: ' + mode]
                 and [_stamp(s.removeprefix('DATA DA PUBLICAÇÃO: ')) for s in fields if s.startswith('DATA DA PUBLICAÇÃO: ')]
                 == [day], 'PBH member detail does not support the issuer, modality and date')
        seen.add(url)
        verified.append({'kind': 'institution_archive_lead', 'url': url, 'listing_url': query['url'],
                         'title': rows[url], 'date': day, 'date_origin': 'pbh_member_edital_publication_date', 'modality': mode})
    missing = rows.keys() - seen
    _require(all(any(gap['url'] == url and gap['kind'] == 'pbh_member_recruitment_index' for gap in result['gaps'])
                 for url in missing), 'PBH member archive lost detail rows without a coverage gap')
    return verified, bool(missing)


def verify_pbh_member(result, home, scope, coverage, receipts, bodies):
    """Reconstruct one member's date-filtered recruitment leads from its official source."""
    _require(coverage['url'] == INDEX and coverage['source_url'] == home and not result['editions'],
             'PBH member recruitment has an unexpected source')
    slug = _member_department(home, scope, result['member_source']['member_name'], coverage, receipts, bodies)
    by_mode = {query['modality']: query for query in coverage['queries']}
    _require(len(by_mode) == len(coverage['queries']) and by_mode.keys() <= set(MODES.values()),
             'PBH member recruitment includes a duplicate or extra modality')
    leads, partial = [], False
    for mode in MODES.values():
        if mode not in by_mode:
            _require(any(gap.get('modality') == mode and gap['kind'] == 'pbh_member_recruitment_index'
                         for gap in result['gaps']), 'PBH member recruitment lost a modality')
            partial = True
            continue
        verified, missing = _member_query(by_mode[mode], mode, coverage['department_value'], slug, result, receipts, bodies)
        leads.extend(verified)
        partial |= missing
    _require(coverage['status'] == ('partial' if partial else 'checked')
             and leads == [row for row in result['publications'] if row.get('date_origin') == 'pbh_member_edital_publication_date'],
             'PBH member recruitment claim disagrees with the retained forms and publication dates')
