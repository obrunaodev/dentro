"""Retain the TRT10 legacy archive scope advertised by the court."""
from datetime import datetime
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import digest
from rebuild.listings.range_archive import _nodes, _selector, _url, read_archive_html
from rebuild.listings.range_calendars import _one
from rebuild.listings.range_http import SourceFailure


KIND = 'court_normative_legacy_scope'
TRT10_HOME = 'https://www.trt10.jus.br/normas/'
LEGACY = TRT10_HOME + '?pagina=atos_normativos/index.php'
CURRENT = 'https://atosnormativos.trt10.jus.br/'


def _caption(node):
    return normalized(' '.join(node['text']))


def legacy_cutoff(response):
    """Read the official historical cutoff and require its notice to name the current repository."""
    if response.url != LEGACY:
        raise SourceFailure('court_normative_legacy_redirect_unverified')
    reader = read_archive_html(response)
    form = _one(reader, 'form#trt10Search')
    title = _one(reader, 'h1', form)
    if (_caption(title) != 'atos normativos' or
            form['attrs'].get('action') != '/normas/atos_normativos/pesquisa_ato.php'):
        raise SourceFailure('court_normative_legacy_form_unverified')
    warnings = []
    for paragraph in _nodes(reader, _selector('p'), form):
        caption = _caption(paragraph)
        match = re.fullmatch(r'sistema atualizado com atos normativos ate (\d{2}/\d{2}/\d{4}) ?[.] '
                             r'para documentos posteriores a esse periodo, consulte o endereco: '
                             r'atosnormativos[.]trt10[.]jus[.]br', caption)
        if match:
            link = _one(reader, 'a[href]', paragraph)
            if _url(link, response.url) != CURRENT:
                raise SourceFailure('court_normative_legacy_current_link_unverified')
            warnings.append(datetime.strptime(match[1], '%d/%m/%Y').date())
    if len(warnings) != 1:
        raise SourceFailure('court_normative_legacy_cutoff_unverified')
    return warnings[0]


def observe_legacy_cutoff(landing, current, window, fetch, result):
    """Record historical scope separately from the inaccessible current archive."""
    if landing.url != TRT10_HOME or urlsplit(current)._replace(query='').geturl() != CURRENT:
        return
    try:
        links = {_url(node, landing.url) for node in read_archive_html(landing).links
                 if _caption(node) == 'atos normativos, resolucoes e regimento interno'}
        if links != {LEGACY}:
            raise SourceFailure('court_normative_legacy_navigation_unverified')
        response = fetch(LEGACY, parent=landing.url)
        cutoff = legacy_cutoff(response)
    except (ValueError, OSError) as error:
        result['gaps'].append({'kind': KIND, 'url': LEGACY, 'reason': str(error)[:240]})
        return
    result['archive_coverage'].append({'kind': KIND, 'status': 'observed', 'url': LEGACY,
                                       'pages': [{'url': LEGACY, 'sha256': digest(response.raw)}],
                                       'coverage_ends_on': cutoff.isoformat(), 'current_repository': current})
    reason = ('court_normative_legacy_outside_requested_window' if window[1] > cutoff
              else 'court_normative_legacy_publication_dates_unqualified')
    result['gaps'].append({'kind': KIND, 'url': LEGACY, 'reason': reason, 'coverage_ends_on': cutoff.isoformat(),
                           'window': [day.isoformat() for day in window]})
