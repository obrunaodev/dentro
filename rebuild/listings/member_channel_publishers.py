"""Replay retained publisher evidence before enrolling members from official directories."""
from collections import defaultdict
import re

from pypdf.errors import PdfReadError

from rebuild.blind.handoff_html import normalized
from rebuild.listings import daily_local_openings
from rebuild.institutions.source import canonical, digest
from rebuild.listings.member_channels import institution_id
from rebuild.listings.range_http import MIB, Response, SourceFailure
from rebuild.listings.range_member_archive import _listed_homepage
from rebuild.listings.range_trf6_notices import HOME, KIND, NOTICES, scan_trf6_notices


MG_ROOT = 'mg-executive'
MG_DIRECTORY = 'https://www.mg.gov.br/estrutura-governamental'
MG_PUBLISHER = 'mg-publication'
MG_SECTION = 'Diário do Executivo'
CNJ_ROOT = 'judiciary-directory'
CNJ_DIRECTORY = 'https://www.cnj.jus.br/poder-judiciario/tribunais/'
TRF6_PROFILE = CNJ_DIRECTORY + 'tribunal-regional-federal-da-6a-regiao-trf6/'
TRF6_PUBLISHER = 'trf6-administrative-notices'


def _issuer_name(name):
    # The roster's display label may append the official acronym after a separator.
    full = normalized(name).replace('–', '-').replace('—', '-')
    base, _, acronym = full.rpartition(' - ')
    return (base, acronym) if base and re.fullmatch(r'[a-z][a-z0-9.]{1,19}', acronym) else (full, '')


def _mg_openings(payload, bodies):
    root, day = daily_local_openings._source(payload)
    if root != MG_PUBLISHER:
        raise SourceFailure('mg_member_route_publisher_unverified')
    pdfs, seen = {}, set()
    # The discovery/capture reader yields complete acts and PDF evidence in one pass.
    for item, (raw, _, receipt, _) in daily_local_openings._mg_candidates(payload, bodies, day):
        publication = item['publication_id']
        if publication in seen:
            raise SourceFailure('Duplicate native opening identity in one official checkpoint')
        seen.add(publication)
        key = receipt['sha256']
        if key not in pdfs:
            pdfs[key] = digest(raw)
        yield {
            'publication_id': publication, 'title': item['title'], 'issuer': item['agency'],
            'notice_number': item['notice_number'], 'notice_year': item['notice_year'],
            'publication_date': item['date'], 'edition_id': item['edition_id'], 'url': item['gazette_url'],
            'pages': [item['page_start'], item['page_end']], 'pdf_sha256': pdfs[key],
        }


def mg_route_snapshot(members, roster_evidence, publication_payload, bodies):
    """Derive only uniquely named member issuers from complete original opening acts."""
    evidence = {**roster_evidence, 'publication_state': publication_payload['state']}
    snapshot = {'version': 1, 'protocol': MG_PUBLISHER, 'publisher_url': daily_local_openings.MINAS,
                'state': 'unavailable', 'evidence': evidence, 'routes': []}
    try:
        editions = [item for item in publication_payload['editions']
                    if normalized(item['title']) == normalized(MG_SECTION) and 'pdf_url' in item]
        if len(editions) != 1:
            raise SourceFailure('mg_member_route_executive_edition_unavailable')
        openings = list(_mg_openings(publication_payload, bodies))
    except (ValueError, OSError, PdfReadError) as error:
        evidence['reason'] = str(error)[:240]
        return snapshot
    edition, = editions
    evidence['edition'] = {key: edition[key] for key in ('id', 'date', 'listing_url', 'pdf_response_sha256')}
    by_name, by_member = defaultdict(set), defaultdict(list)
    for member in members:
        name, acronym = _issuer_name(member['name'])
        by_name[name].add((institution_id(MG_ROOT, member), acronym))
    evidence['unmatched_openings'] = []
    for opening in openings:
        name, acronym = _issuer_name(opening['issuer'])
        matches = {identity for identity, official in by_name[name] if not acronym or not official or acronym == official}
        if len(matches) == 1:
            by_member[matches.pop()].append(opening)
        else:
            evidence['unmatched_openings'].append(opening)
    snapshot.update(state='verified', routes=[
        {'institution_id': identity, 'selector': {'section': MG_SECTION, 'openings': matched}}
        for identity, matched in sorted(by_member.items())
    ])
    return snapshot


def _trf6_replay(profile, payload, bodies, window):
    def retained(url, *, parent=None, limit=3 * MIB, timeout=None):
        statuses = {row['status'] for row in payload['requests'] if row['url'] == url and row['parent'] == parent
                    and row['method'] == 'GET' and row['status'] is not None}
        if len(statuses) > 1:
            raise SourceFailure('trf6_member_route_conflicting_http_receipts')
        if statuses:
            status, = statuses
            if 400 <= status <= 599:
                return Response(url, b'', status, {})
        row, raw = daily_local_openings._request(payload, bodies, url, parent=parent, limit=limit)
        return Response(url, raw, 200, row.get('replay_headers', {}))

    directory_profile = retained(TRF6_PROFILE)
    if _listed_homepage(directory_profile, profile['member_discovery']) != HOME:
        raise SourceFailure('trf6_member_route_homepage_unverified')
    home = retained(HOME, parent=TRF6_PROFILE)
    original = [item for item in payload.get('archive_coverage', ()) if item['kind'] == KIND]
    rows = [item for item in payload['publications'] if item.get('date_origin') == KIND]
    if len(original) != 1:
        raise SourceFailure('trf6_member_route_listing_replay_unverified')
    version = original[0].get('inventory_version', 1)
    if type(version) is not int or version not in (1, 2):
        raise SourceFailure('trf6_notice_inventory_version_unverified')
    replay = {'archive_coverage': [], 'publications': [], 'gaps': []}
    scan_trf6_notices(home, window, retained, replay, inventory_version=version)
    if original != replay['archive_coverage'] or rows != replay['publications']:
        raise SourceFailure('trf6_member_route_listing_replay_unverified')
    return original[0], rows


def trf6_route_snapshot(member, profile, payload, bodies, window, roster_evidence):
    """Rebind the CNJ profile to the court's Editais index independently of date completeness."""
    evidence = {**roster_evidence, 'member_url': member['url']}
    snapshot = {'version': 1, 'protocol': TRF6_PUBLISHER, 'publisher_url': NOTICES,
                'state': 'unavailable', 'evidence': evidence, 'routes': []}
    try:
        if member['url'] != TRF6_PROFILE or payload['root_url'] != TRF6_PROFILE:
            raise SourceFailure('trf6_member_route_directory_profile_unverified')
        index, rows = _trf6_replay(profile, payload, bodies, window)
    except (ValueError, OSError) as error:
        evidence['reason'] = str(error)[:240]
        return snapshot
    evidence.update(index=index, publications_in_window=len(rows), publications_sha256=digest(canonical(rows)))
    snapshot.update(state='verified', routes=[
        {'institution_id': institution_id(CNJ_ROOT, member), 'selector': {'index_url': index['url']}}
    ])
    return snapshot
