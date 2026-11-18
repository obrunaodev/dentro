"""Retain a historical archive's stated cutoff and its link to the court's current repository."""
from datetime import datetime
import re
from urllib.parse import urljoin, urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import digest
from rebuild.listings.range_archive import _nodes, _selector, _url, read_archive_html
from rebuild.listings.range_calendars import _one
from rebuild.listings.range_http import SourceFailure


KIND = 'court_normative_legacy_scope'


def _caption(node):
    return normalized(' '.join(node['text']))


def legacy_cutoff(response, expected, current):
    """Read the official historical cutoff and require its notice to name the current repository."""
    if response.url != expected:
        raise SourceFailure('court_normative_legacy_redirect_unverified')
    reader = read_archive_html(response)
    forms = [node for node in _nodes(reader, _selector('form'))
             if any(_caption(title) == 'atos normativos' for title in _nodes(reader, _selector('h1'), node))]
    if len(forms) != 1:
        raise SourceFailure('court_normative_legacy_form_unverified')
    form, = forms
    title = _one(reader, 'h1', form)
    if (_caption(title) != 'atos normativos' or
            not form['attrs'].get('action') or
            urlsplit(urljoin(expected, form['attrs']['action'])).netloc != urlsplit(expected).netloc):
        raise SourceFailure('court_normative_legacy_form_unverified')
    warnings = []
    for paragraph in _nodes(reader, _selector('p'), form):
        caption = _caption(paragraph)
        match = re.fullmatch(r'sistema atualizado com atos normativos ate (\d{2}/\d{2}/\d{4}) ?[.] '
                             r'para documentos posteriores a esse periodo, consulte o endereco: '
                             + re.escape(urlsplit(current).hostname), caption)
        if match:
            link = _one(reader, 'a[href]', paragraph)
            if _url(link, response.url) != urlsplit(current)._replace(query='').geturl():
                raise SourceFailure('court_normative_legacy_current_link_unverified')
            warnings.append(datetime.strptime(match[1], '%d/%m/%Y').date())
    if len(warnings) != 1:
        raise SourceFailure('court_normative_legacy_cutoff_unverified')
    return warnings[0]


def observe_legacy_cutoff(landing, current, window, fetch, result):
    """Record historical scope separately from the inaccessible current archive."""
    links = {_url(node, landing.url) for node in read_archive_html(landing).links
             if _caption(node) == 'atos normativos, resolucoes e regimento interno'}
    if not links:
        return
    url = landing.url
    try:
        if len(links) != 1 or urlsplit(next(iter(links))).netloc != urlsplit(landing.url).netloc:
            raise SourceFailure('court_normative_legacy_navigation_unverified')
        url, = links
        response = fetch(url, parent=landing.url)
        cutoff = legacy_cutoff(response, url, current)
    except (ValueError, OSError) as error:
        result['gaps'].append({'kind': KIND, 'url': url, 'reason': str(error)[:240]})
        return
    result['archive_coverage'].append({'kind': KIND, 'status': 'observed', 'url': url,
                                       'pages': [{'url': url, 'sha256': digest(response.raw)}],
                                       'coverage_ends_on': cutoff.isoformat(), 'current_repository': current})
    reason = ('court_normative_legacy_outside_requested_window' if window[1] > cutoff
              else 'court_normative_legacy_publication_dates_unqualified')
    result['gaps'].append({'kind': KIND, 'url': url, 'reason': reason, 'coverage_ends_on': cutoff.isoformat(),
                           'window': [day.isoformat() for day in window]})
