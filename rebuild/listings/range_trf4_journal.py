"""Read the TRF4 monthly archive of administrative journal editions."""
from datetime import datetime, timedelta
from itertools import groupby
import re
from zoneinfo import ZoneInfo

from rebuild.core.text import dates, normalized
from rebuild.core.urls import canonical_url
from rebuild.core.encoding import digest
from rebuild.listings.range_archive import _nodes, _selector, _url, read_archive_html
from rebuild.listings.range_calendars import Scripts, _one
from rebuild.listings.range_content import _pdf_text
from rebuild.transport.http import MAX_RESPONSE, MIB, SourceFailure
from rebuild.listings.publisher_rules import TRF4_MONTH_FORM


HOME = 'https://www.trf4.jus.br/trf4/controlador.php?acao=principal'
JOURNAL = 'https://www.trf4.jus.br/trf4/diario/'
KIND = 'trf4_administrative_editions'
MONTHS = ('janeiro', 'fevereiro', 'marco', 'abril', 'maio', 'junho', 'julho', 'agosto',
          'setembro', 'outubro', 'novembro', 'dezembro')
ACT_LABEL = re.compile(r'(\d\d/\d\d/20\d\d) - diario eletronico( extraordinario)? n[ºo] (\d{1,6})')


def _caption(node):
    return normalized(' '.join(node['text']))


def _get(fetch, url, parent, *, limit=3 * MIB):
    response = fetch(url, parent=parent, limit=limit)
    if response.url != url:
        raise SourceFailure('trf4_journal_unexpected_redirect')
    return response


def _month_control(home, fetch):
    paths = {_url(node, home.url) for node in read_archive_html(home).links
             if _caption(node) == 'diario eletronico'}
    if paths != {JOURNAL + 'index.php'}:
        raise SourceFailure('trf4_journal_menu_unverified')
    journal = _get(fetch, paths.pop(), home.url)
    button = _one(read_archive_html(journal), 'input#botaoPesquisa')['attrs']
    if (normalized(button.get('value', '')) != 'pesquisar diario eletronico'
            or button.get('onclick') != "location.href='consulta_diario.php'"):
        raise SourceFailure('trf4_journal_search_unverified')
    search = _get(fetch, JOURNAL + 'consulta_diario.php', journal.url)
    reader = read_archive_html(search)
    controls = _one(reader, 'select[name=edAnteriores]')
    buttons = [node for node in _nodes(reader, _selector('input[onclick]'))
               if node['attrs']['onclick'] == 'edicoesAnteriores()']
    if len(buttons) != 1:
        raise SourceFailure('trf4_journal_month_control_unverified')
    links = Scripts(search.raw.decode('iso-8859-1').encode()).links
    scripts = [canonical_url(link, search.url) for link in links
               if re.fullmatch(r'js/js_consulta_diario[.]js\?[a-zA-Z0-9.-]{1,80}', link)]
    if len(scripts) != 1:
        raise SourceFailure('trf4_journal_month_script_unverified')
    script = _get(fetch, scripts[0], search.url)
    if not re.search(rb'function edicoesAnteriores\(\)\s*\{\s*f = document[.]form;\s*'
                     rb'f[.]action = "edicoes_anteriores[.]php";\s*f[.]submit\(\);\s*\}', script.raw):
        raise SourceFailure('trf4_journal_month_action_unverified')
    options = _nodes(reader, _selector('option'), controls)
    months = {node['attrs'].get('value'): _caption(node) for node in options}
    if len(months) != len(options):
        raise SourceFailure('trf4_journal_month_option_ambiguous')
    return script, months


def _month_rows(response, key):
    reader = read_archive_html(response)
    content = _one(reader, 'div#divConteudo')
    title = _one(reader, 'strong.titulo', content)
    form = [node for node in _nodes(reader, _selector('form'), content) if node['attrs'].get('name') == 'form']
    if len(form) != 1 or _caption(title) != 'diario eletronico - edicoes anteriores':
        raise SourceFailure('trf4_journal_month_response_unverified')
    rows = [node for node in reader.nodes if node['parents'] and node['parents'][-1] is form[0]
            and node['tag'] in ('a', 'b', 'div')]
    year, month = key
    headings = [_caption(node) for node in rows if node['tag'] == 'b']
    if headings != [f'{MONTHS[month - 1]} {year}', 'publicacoes judiciais', 'publicacoes administrativas']:
        raise SourceFailure('trf4_journal_month_identity_unverified')
    administrative = next(index for index, node in enumerate(rows) if _caption(node) == headings[-1])
    end = next((index for index in range(administrative + 1, len(rows)) if rows[index]['tag'] == 'div'), len(rows))
    entries = {}
    for node in rows[administrative + 1:end]:
        match = ACT_LABEL.fullmatch(_caption(node))
        if node['tag'] != 'a' or match is None:
            raise SourceFailure('trf4_journal_edition_caption_unverified')
        day = datetime.strptime(match[1], '%d/%m/%Y').date()
        url = _url(node, response.url)
        if ((day.year, day.month) != key or not url.startswith(JOURNAL)
                or re.fullmatch(r'/trf4/diario/download[.]php\?id_publicacao=[1-9][0-9]{0,8}',
                                url.removeprefix('https://www.trf4.jus.br')) is None or url in entries):
            raise SourceFailure('trf4_journal_edition_identity_unverified')
        entries[url] = (day, match[3], bool(match[2]))
    if not entries:
        raise SourceFailure('trf4_journal_empty_month_unverified')
    return entries


def _edition(response, index, day, serial, extraordinary, deadline):
    if response.headers.get('content-type', '').partition(';')[0].lower() != 'application/pdf':
        raise SourceFailure('trf4_journal_edition_not_pdf')
    head = normalized(_pdf_text(response.raw, deadline)[0][:850])
    prefix = 'diario eletronico da justica federal da 4ª regiao'
    if (not head.startswith(prefix) or 'publicacoes administrativas' not in head
            or re.search(rf'\bn[ºo]\s*{serial}\s*-', head[:230]) is None
            or dates(head[:230]) != {day.isoformat()}):
        raise SourceFailure('trf4_journal_pdf_identity_unverified')
    return {'id': digest(response.url.encode()), 'url': index.url, 'date': day.isoformat(),
            'title': f'Diário Eletrônico da Justiça Federal da 4ª Região · Administrativo nº {serial}',
            'date_basis': 'disclosure_date', 'extraordinary': extraordinary,
            'pdf_url': response.url, 'pdf_final_url': response.url,
            'pdf_sha256': digest(response.raw)}


def _scan_month(key, days, script, months, fetch, result):
    year, month = key
    value = f'{year}_{month}'
    if months.get(value) != f'{MONTHS[month - 1]} {year}':
        raise SourceFailure('trf4_journal_month_not_offered')
    index = fetch(TRF4_MONTH_FORM, parent=script.url, method='POST', body=f'edAnteriores={value}'.encode(),
                  headers={'content-type': 'application/x-www-form-urlencoded'})
    entries = _month_rows(index, key)
    today = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
    coverage = {'kind': KIND, 'url': index.url, 'sha256': digest(index.raw), 'month': f'{year}-{month:02d}',
                'date_basis': 'disclosure_date', 'listing_urls': [index.url], 'days': []}
    result['archive_coverage'].append(coverage)
    for day in days:
        rows = [(url, serial, special) for url, (stamp, serial, special) in entries.items() if stamp == day]
        if not rows and day >= today:
            result['gaps'].append({'kind': KIND, 'reason': 'trf4_journal_disclosure_day_pending',
                                   'date': day.isoformat(), 'url': index.url})
            continue
        coverage['days'].append({'date': day.isoformat(), 'edition_urls': [url for url, _, _ in rows]})
        for url, serial, special in rows:
            try:
                pdf = _get(fetch, url, index.url, limit=MAX_RESPONSE)
                result['editions'].append(_edition(pdf, index, day, serial, special, fetch.deadline))
            except (ValueError, OSError) as error:
                result['gaps'].append({'kind': KIND, 'reason': str(error)[:240], 'date': day.isoformat(), 'url': url})


def scan_trf4_editions(home, window, fetch, result):
    """Verify the TRF4 administrative archive independently of the court's recruitment pages."""
    if home.url != HOME:
        return
    if (window[1] - window[0]).days > 30:
        result['gaps'].append({'kind': KIND, 'reason': 'trf4_journal_month_window_unqualified', 'url': home.url})
        return
    days = [window[0] + timedelta(days=offset) for offset in range((window[1] - window[0]).days + 1)]
    try:
        script, months = _month_control(home, fetch)
    except (ValueError, OSError) as error:
        result['gaps'].append({'kind': KIND, 'reason': str(error)[:240], 'url': home.url})
        return
    for key, group in groupby(days, key=lambda day: (day.year, day.month)):
        try:
            _scan_month(key, list(group), script, months, fetch, result)
        except (ValueError, OSError) as error:
            result['gaps'].append({'kind': KIND, 'reason': str(error)[:240], 'url': TRF4_MONTH_FORM,
                                   'month': f'{key[0]}-{key[1]:02d}'})
