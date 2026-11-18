"""Read the official PBH recruitment index for members named in its department filter."""
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import digest
from rebuild.listings.range_archive import _url, read_archive_html
from rebuild.listings.range_http import SourceFailure
from rebuild.listings.range_pbh_recruitment import (
    ARCHIVE, HOME, MODALITIES, ORGAN, _children, _detail_date, _get, _index, _query, _text,
)


KIND = 'pbh_member_recruitment_index'
DATE_ORIGIN = 'pbh_member_edital_publication_date'


def _archive_linked(home):
    for anchor in read_archive_html(home).links:
        if normalized(_text(anchor)) != 'oportunidades de trabalho':
            continue
        try:
            if _url(anchor, home.url) == ARCHIVE:
                return True
        except ValueError:
            continue
    return False


def _option(baseline, scope, name):
    _index(baseline, 'All')
    reader = read_archive_html(baseline)
    slug = urlsplit(scope).path.strip('/')
    labels = {normalized(name).removeprefix('secretaria municipal de '), normalized(name), slug.replace('-', ' ')}
    controls = _children(reader, f'select[name={ORGAN}]')
    if len(controls) != 1:
        raise SourceFailure('pbh_member_recruitment_department_filter_unverified')
    found = [(node['attrs']['value'], _text(node)) for node in _children(reader, 'option[value]', controls[0])
             if normalized(_text(node)) in labels]
    if len(found) != 1 or re.fullmatch(r'[1-9][0-9]{0,9}', found[0][0]) is None:
        raise SourceFailure('pbh_member_recruitment_department_unqualified')
    return found[0]


def _inspect_mode(fetch, mode, issuer, slug, window, coverage, result):
    index, links = _query(fetch, mode, window, issuer=issuer)
    proof = {'modality': mode, 'url': index.url, 'sha256': digest(index.raw), 'details': [], 'rows': len(links)}
    coverage['queries'].append(proof)
    for url, (route, title) in links.items():
        try:
            if route != slug:
                raise SourceFailure('pbh_member_recruitment_listing_outside_member')
            detail = _get(fetch, url, index.url)
            _, published = _detail_date(read_archive_html(detail), mode)
            if not window[0] <= published <= window[1]:
                raise SourceFailure('pbh_member_recruitment_date_disagreement')
        except (ValueError, OSError) as error:
            coverage['status'] = 'partial'
            result['gaps'].append({'kind': KIND, 'reason': str(error)[:240], 'url': url})
            continue
        day = published.isoformat()
        proof['details'].append({'url': detail.url, 'sha256': digest(detail.raw), 'date': day})
        result['publications'].append({'kind': 'institution_archive_lead', 'url': url, 'listing_url': index.url,
                                       'title': title[:500], 'date': day, 'date_origin': DATE_ORIGIN, 'modality': mode})


def scan_pbh_member_recruitment(home, scope, name, window, fetch, result):
    """Follow the member's own archive link and require an exact publisher department match."""
    if not scope.startswith(HOME):
        return
    try:
        if not _archive_linked(home):
            return
        baseline = _get(fetch, ARCHIVE, home.url)
        issuer, label = _option(baseline, scope, name)
    except (ValueError, OSError) as error:
        result['gaps'].append({'kind': KIND, 'reason': str(error)[:240], 'url': ARCHIVE})
        return
    coverage = {'kind': KIND, 'status': 'checked', 'url': baseline.url, 'source_url': home.url,
                'sha256': digest(baseline.raw), 'department_value': issuer, 'department_label': label, 'queries': []}
    result['archive_coverage'].append(coverage)
    slug = urlsplit(scope).path.strip('/')
    for mode in MODALITIES:
        try:
            _inspect_mode(fetch, mode, issuer, slug, window, coverage, result)
        except (ValueError, OSError) as error:
            coverage['status'] = 'partial'
            result['gaps'].append({'kind': KIND, 'reason': str(error)[:240], 'url': ARCHIVE, 'modality': mode})
