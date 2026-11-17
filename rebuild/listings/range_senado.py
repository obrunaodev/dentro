"""Read the Senate's public administrative bulletin by exact publication date."""
import re
from urllib.parse import urlencode, urlsplit

from rebuild.blind.handoff_trust import canonical_url
from rebuild.listings.range_archive import _navigate, _nodes, _selector, read_archive_html
from rebuild.listings.range_calendars import Scripts, _caption, _edition, _one, scan_exact_days
from rebuild.listings.range_http import SourceFailure


SENADO = 'https://www.senado.leg.br'
SENADO_HOME = SENADO + '/'
SENADO_PORTAL = 'https://www12.senado.leg.br'
BASF = SENADO + '/transparencia/gestgov/basf.asp'
BASF_SCRIPT = '../js/funcoes_basf.js'
BASF_PATH = '/transparencia/adm/basf/procuraBAP.asp'
BASF_EMPTY = 'Não encontrado boletim para a data informada.'
BASF_MONTHS = ('jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez')
BASF_CAPTION = r'n[º°]: ([0-9]+) - Seção ([0-9]+)(?: - [0-9]+ª edição)? de ([0-9]{2}/[0-9]{2}/[0-9]{4})'


def _basf_edition(response, day, target, caption=None):
    if not target:
        raise SourceFailure('senado_bulletin_document_missing')
    target = canonical_url(target, response.url)
    parts = urlsplit(target)
    month = BASF_MONTHS[day.month - 1]
    name = re.fullmatch(rf'/transparencia/SECRH/BASF/{day.year}/{day.month:02d}{month}/Bap([0-9]+)_([0-9]+)[.]pdf',
                        parts.path, re.I)
    if not name:
        raise SourceFailure('senado_bulletin_document_unqualified')
    number, section = name.groups()
    if caption is not None:
        stamp = re.fullmatch(BASF_CAPTION, caption)
        if not stamp or stamp.groups() != (number, section, day.strftime('%d/%m/%Y')):
            raise SourceFailure('senado_bulletin_caption_mismatch')
    return _edition(day, response.url, target, caption or f'BASF nº {number} - Seção {section}')


def _basf_editions(response, day):
    reader = read_archive_html(response)
    structure = [node for node in reader.nodes if node['tag'] == 'div' and not node['parents']]
    if len(structure) != 1 or structure[0]['attrs'].get('id') not in ('zeroBASF', 'umBASF', 'variosBASFs'):
        raise SourceFailure('senado_bulletin_listing_unqualified')
    container = structure[0]
    kind = container['attrs']['id']
    if any({'onclick', 'src'} & node['ambiguous_attrs'] for node in reader.nodes):
        raise SourceFailure('senado_bulletin_listing_ambiguous')
    frames = _nodes(reader, _selector('iframe'), container)
    controls = _nodes(reader, _selector('[onclick]'), container)
    if kind == 'zeroBASF':
        if _caption(container) != BASF_EMPTY or frames or controls or reader.links:
            raise SourceFailure('senado_bulletin_empty_unqualified')
        return []
    if len(frames) != 1 or reader.links:
        raise SourceFailure('senado_bulletin_document_frame_unqualified')
    if kind == 'umBASF':
        if controls:
            raise SourceFailure('senado_bulletin_single_document_unqualified')
        return [_basf_edition(response, day, frames[0]['attrs'].get('src'))]
    if (frames[0]['attrs'].get('id') != 'mostraBASF' or 'src' in frames[0]['attrs']
            or not 2 <= len(controls) <= 100 or any(node['tag'] != 'span' for node in controls)):
        raise SourceFailure('senado_bulletin_multiple_documents_unqualified')
    editions = []
    for node in controls:
        link = re.fullmatch(r"selecionaBASF\('([^']+)'\);?", node['attrs']['onclick'])
        editions.append(_basf_edition(response, day, link.group(1) if link else None, _caption(node)))
    return editions


def _basf_script(entry, fetch):
    reader = read_archive_html(entry)
    field = _one(reader, 'input#datepickerBASF')
    if field['attrs'].get('name') != 'datep' or BASF_SCRIPT not in Scripts(entry.raw).links:
        raise SourceFailure('senado_bulletin_date_filter_unqualified')
    url = canonical_url(BASF_SCRIPT, entry.url)
    script = fetch(url, parent=entry.url)
    if (script.url != url or f"url: '{BASF_PATH}'".encode() not in script.raw
            or b"data: 'datep=' + dia" not in script.raw or b"type: 'get'" not in script.raw):
        raise SourceFailure('senado_bulletin_endpoint_undeclared')
    return script


def scan_senado(root, window, fetch, profile):
    """Follow Câmara's official Senate link to BASF listings and PDF evidence."""
    landing = _navigate(fetch(root), [SENADO_HOME], fetch)
    if landing.url != SENADO_PORTAL + '/hpsenado':
        raise SourceFailure('senado_portal_redirect_unqualified')
    entry = _navigate(landing, [SENADO_PORTAL + '/perguntas-frequentes', BASF], fetch)
    if entry.url != BASF:
        raise SourceFailure('senado_bulletin_entry_redirected')
    script = _basf_script(entry, fetch)
    return scan_exact_days(window, fetch, script.url, profile['archive_scope'],
                           lambda day: SENADO + BASF_PATH + '?' + urlencode({'datep': day.strftime('%d/%m/%Y')}),
                           _basf_editions, kind='senado_basf_calendar')
