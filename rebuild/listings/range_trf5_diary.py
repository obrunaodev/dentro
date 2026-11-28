"""Capture and replay administrative diary editions from the CNJ-enrolled TRF5 member."""
from datetime import date, datetime, timedelta
from itertools import groupby
import json
import re
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from rebuild.core.text import normalized
from rebuild.core.encoding import canonical, digest
from rebuild.listings.member_channels import institution_id
from rebuild.listings.range_archive import _nodes, _selector, read_archive_html
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_handoff import _body
from rebuild.transport.http import MAX_RESPONSE, MIB, Response, SourceFailure
from rebuild.transport.bodies import retain
from rebuild.listings.range_trf5_acts import ISSUER_NAME, PROOF_TYPE, evidence, find_acts
from rebuild.listings.range_trf5_calendar import CALENDAR, RESOLUTION, calendar_link, legal_day, read_calendar
from rebuild.listings.range_trf5_citations import CITATION_HOSTS, resolve_opening
from rebuild.listings.range_trf5_form import (
    DiarySession, HOME, MONTHS, PROFILE, TRF5_DIARY, TRF5_DIARY_FORM, parse_inventory, verify_navigation,
)


KIND = 'trf5_administrative_editions'
DIRECTORY_ROOT = 'judiciary-directory'
DIRECTORY_URL = 'https://www.cnj.jus.br/poder-judiciario/tribunais/'
CNJ_NATIVE = '169373'
MAX_WINDOW = 31
MAX_CLOSURE = 14
TZ = ZoneInfo('America/Sao_Paulo')
DIARY_HOSTS = CITATION_HOSTS | {urlsplit(TRF5_DIARY).hostname}
WEEKDAYS = ('segunda-feira', 'terca-feira', 'quarta-feira', 'quinta-feira',
            'sexta-feira', 'sabado', 'domingo')


def _root_profile(profile):
    reader = read_archive_html(profile)
    bodies = _nodes(reader, _selector(f'body.page-id-{CNJ_NATIVE}'))
    if profile.url != PROFILE or len(bodies) != 1:
        raise SourceFailure('trf5_directory_issuer_unverified')


def _edition(pdf, day, serial, published, deadline):
    pages = _pdf_text(pdf.raw, deadline)
    passport = (rf'diario eletronico administrativo trf5 n[ºo]\s*{re.escape(serial)} recife - pe, '
                rf'disponibilizacao:\s*{WEEKDAYS[day.weekday()]},\s*0?{day.day} {MONTHS[day.month - 1]} {day.year}')
    printed = re.compile(r'codigo de autenticacao:\s*([0-9]+(?:-[0-9]+){3})\s*([0-9]+)/([0-9]+)\s*$')
    codes = set()
    for number, page in enumerate(pages, 1):
        text = normalized(page)
        footer = printed.search(text)
        if (not text.startswith('republica federativa do brasil poder judiciario ' + normalized(ISSUER_NAME))
                or not re.search(passport, text[:350])
                or footer is None or (int(footer[2]), int(footer[3])) != (number, len(pages))):
            raise SourceFailure('trf5_diary_pdf_identity_unverified')
        codes.add(footer[1])
    if len(codes) != 1:
        raise SourceFailure('trf5_diary_pdf_authentication_code_unverified')
    stable_id = digest(canonical([KIND, day.isoformat(), serial]))
    return {'id': stable_id, 'url': TRF5_DIARY, 'date': day.isoformat(), 'available_on': day.isoformat(),
            'published_on': published.isoformat() if published else None, 'edition': serial,
            'title': f'Diário Eletrônico Administrativo TRF5 {serial}', 'date_basis': 'availability_date',
            'publication_date_basis': RESOLUTION if published else None, 'pdf_url': TRF5_DIARY_FORM,
            'pdf_sha256': digest(pdf.raw), 'pdf_expected_pages': len(pages), 'reader': KIND,
            'publisher_authentication_code': codes.pop()}, pages


def _receipt(result, *, reason, url=TRF5_DIARY, **details):
    result['gaps'].append({'kind': KIND, 'reason': reason, 'url': url, **details})


def _candidate(lead, edition, proof, window, home, fetch, result):
    when = edition['published_on']
    observation = {'identity': lead['identity'], 'page': lead['page'], 'progress': lead['progress'],
                   'edition_id': edition['id'], 'available_on': edition['available_on'], 'published_on': when}
    reason = lead.get('reason')
    if reason:
        result['official_act_observations'].append({**observation, 'status': 'unresolved', 'reason': reason})
        _receipt(result, reason=reason, date=when, edition=edition['edition'], page=lead['page'])
        return
    try:
        opening, bridge = resolve_opening(lead, home, fetch)
        if when is None:
            raise SourceFailure('trf5_legal_publication_date_unverified')
        item, binding = evidence(lead, edition, opening, bridge, proof)
    except (ValueError, OSError) as error:
        reason = str(error)[:240]
        result['official_act_observations'].append({**observation, 'status': 'unresolved', 'reason': reason})
        _receipt(result, reason=reason, date=when, edition=edition['edition'], page=lead['page'])
        return
    in_scope = window[0] <= date.fromisoformat(when) <= window[1]
    result['official_act_observations'].append({**observation, 'status': 'linked', 'opening': opening,
                                               'qualified_for_intake': in_scope})
    if in_scope:
        result['official_acts'].append(item)
        result['official_act_proofs'].append(binding)


def _capture(session, row, published, proof, window, home, fetch, result):
    available, serial, _ = row
    try:
        pdf = session.edition(*row)
        edition, pages = _edition(pdf, available, serial, published, fetch.deadline)
        text_digest = retain(fetch.directory, '\f'.join(pages).encode())
        leads = find_acts(pages, available)
    except (ValueError, OSError) as error:
        _receipt(result, reason=str(error)[:240], date=available.isoformat(), edition=serial, url=TRF5_DIARY_FORM)
        return
    result['editions'].append(edition)
    result['attachments'].append({'url': TRF5_DIARY_FORM, 'pdf_sha256': edition['pdf_sha256'],
                                  'source_sha256': edition['pdf_sha256'], 'edition_id': edition['id'],
                                  'page_text_sha256': text_digest, 'pages': len(pages)})
    for lead in leads:
        _candidate(lead, edition, proof, window, home, fetch, result)


def _included(available, published, window):
    return (window[0] <= available <= window[1]
            or published is not None and window[0] <= published <= window[1])


def _scan_month(key, window, home, fetch, result, calendar, calendar_sha):
    year, month = key
    session = DiarySession(fetch)
    landing, months, listing, expanded, rows = session.month(year, month)
    proof = {'month': f'{year}-{month:02d}', 'landing_sha256': digest(landing.raw),
             'months_sha256': digest(months.raw), 'listing_sha256': digest(listing.raw),
             'inventory_sha256': digest(expanded.raw), 'calendar_sha256': calendar_sha}
    covered = {'kind': KIND, 'url': TRF5_DIARY_FORM, 'listing_urls': [TRF5_DIARY, TRF5_DIARY_FORM],
               'sha256': proof['inventory_sha256'], 'inventory_rows': len(rows), **proof, 'editions': []}
    result['archive_coverage'].append(covered)
    for row in rows:
        available, serial, _ = row
        published = legal_day(available, calendar) if calendar else None
        if not _included(available, published, window):
            continue
        covered['editions'].append({'edition': serial, 'available_on': available.isoformat(),
                                    'published_on': published.isoformat() if published else None,
                                    'in_availability_window': window[0] <= available <= window[1],
                                    'in_publication_window': published is not None and window[0] <= published <= window[1]})
        if published is None and calendar:
            _receipt(result, reason='trf5_legal_publication_date_unverified', date=available.isoformat(), edition=serial)
        _capture(session, row, published, proof, window, home, fetch, result)


def scan_trf5_diary(home, window, fetch, result):
    """Inventory both date views and queue only evidence with exact legal dates and opening anchors."""
    if fetch.root != PROFILE:
        return
    if home.url != HOME:
        _receipt(result, reason='trf5_homepage_unverified', url=home.url)
        return
    for field in ('official_acts', 'official_act_proofs', 'official_act_observations', 'attachments'):
        result.setdefault(field, [])
    if not 0 <= (window[1] - window[0]).days < MAX_WINDOW:
        _receipt(result, reason='trf5_diary_window_unqualified')
        return
    try:
        profile = fetch(PROFILE)
        _root_profile(profile)
        verify_navigation(home)
    except (ValueError, OSError) as error:
        _receipt(result, reason=str(error)[:240], url=HOME)
        return
    calendar = calendar_sha = None
    try:
        response = fetch(calendar_link(home), parent=HOME)
        calendar = read_calendar(response)
        calendar_sha = digest(response.raw)
        if any(day.year != calendar[0] for day in window):
            _receipt(result, reason='trf5_calendar_year_unavailable', url=CALENDAR)
    except (ValueError, OSError) as error:
        _receipt(result, reason=str(error)[:240], url=CALENDAR)
    today = datetime.now(TZ).date()
    if window[1] >= today:
        _receipt(result, reason='trf5_diary_disclosure_day_pending', date=window[1].isoformat())
    start = window[0] - timedelta(days=MAX_CLOSURE) if calendar else window[0]
    days = [start + timedelta(days=offset) for offset in range((window[1] - start).days + 1)]
    for key, group in groupby(days, key=lambda day: (day.year, day.month)):
        if not any(_included(day, legal_day(day, calendar) if calendar else None, window) for day in group):
            continue
        try:
            _scan_month(key, window, home, fetch, result, calendar, calendar_sha)
        except (ValueError, OSError) as error:
            _receipt(result, reason=str(error)[:240], month=f'{key[0]}-{key[1]:02d}')


class _Retained:
    def __init__(self, payload, directory):
        self.rows = payload['requests']
        self.directory = directory.resolve()
        self.deadline = time.monotonic() + 45
        self.citations = None

    def __call__(self, url, *, parent=None, limit=3 * MIB, timeout=None):
        media = 'application/pdf' if urlsplit(url).hostname == 'pesquisa.in.gov.br' else 'text/html'
        rows = [row for row in self.rows if row.get('url') == url and row.get('parent') == parent
                and row.get('status') == 200 and row.get('method') == 'GET' and 'trf5_phase' not in row]
        if self.citations is not None:
            rows = [row for row in rows if row['sha256'] == self.citations.get(url)]
        return self._body(url, rows, limit, media)

    def bind_citations(self, bridge):
        # A second act can reach the other DOU reader fallback or obtain different HTML wrapper bytes.
        sources = {}
        for key, item in bridge.items():
            if key == 'staff_index':
                sources[item['url']] = item['sha256']
            else:
                sources[item['listing']['url']] = item['listing']['sha256']
                sources[item['pdf_url']] = item['pdf_sha256']
        self.citations = sources

    def form(self, phase, selector, checksum, control=None):
        edges = {'landing': (TRF5_DIARY, HOME, 'GET'), 'months': (TRF5_DIARY_FORM, TRF5_DIARY, 'POST'),
                 'list': (TRF5_DIARY_FORM, TRF5_DIARY_FORM, 'POST'),
                 'expand': (TRF5_DIARY_FORM, TRF5_DIARY_FORM, 'POST'),
                 'edition': (TRF5_DIARY_FORM, TRF5_DIARY_FORM, 'POST')}
        url, parent, method = edges[phase]
        rows = [row for row in self.rows if row.get('url') == url and row.get('parent') == parent
                and row.get('method') == method and row.get('status') == 200 and row.get('trf5_phase') == phase
                and row.get('trf5_selector') == selector and row.get('trf5_control') == control
                and row.get('sha256') == checksum]
        options = (MAX_RESPONSE, 'application/pdf') if phase == 'edition' else (MIB, 'text/html')
        return self._body(url, rows, *options)

    def _body(self, url, rows, limit, media):
        checksums = {row.get('sha256') for row in rows}
        if len(checksums) != 1:
            raise SourceFailure('trf5_diary_retained_request_unverified')
        raw = _body(self.directory, checksums.pop(), limit)
        if any(row['bytes'] != len(raw) for row in rows):
            raise SourceFailure('trf5_diary_retained_size_unverified')
        return Response(url, raw, 200, {'content-type': media})


def _verify_scope(payload, fetch):
    source = payload['member_source']
    if (payload['root_url'] != PROFILE or source['directory_root'] != DIRECTORY_ROOT
            or source['directory_url'] != DIRECTORY_URL
            or source['member_url'] != PROFILE or payload['root']['id'] != institution_id(DIRECTORY_ROOT, {'url': PROFILE})):
        raise SourceFailure('trf5_diary_checkpoint_root_unverified')
    from rebuild.listings.pilot_schedule import PROFILES
    from rebuild.listings.range_member_archive import _listed_homepage

    rule = json.loads(PROFILES.read_bytes())['profiles'][DIRECTORY_ROOT]['member_discovery']
    if rule.get(KIND) is not True:
        raise SourceFailure('trf5_diary_checkpoint_source_disabled')
    profile = fetch(PROFILE)
    _root_profile(profile)
    if _listed_homepage(profile, rule) != HOME:
        raise SourceFailure('trf5_diary_retained_homepage_unverified')
    home = fetch(HOME, parent=PROFILE)
    verify_navigation(home)
    return home


def _verify_edition(evidence_item, proof, fetch, window, home):
    forms = proof['archive']
    landing = fetch.form('landing', None, forms['landing_sha256'])
    calendar = fetch(calendar_link(home), parent=HOME)
    stamp = date.fromisoformat(proof['available_on'])
    month = stamp.strftime('%Y-%m')
    months = fetch.form('months', month, forms['months_sha256'])
    listing = fetch.form('list', month, forms['listing_sha256'])
    expanded = (listing if forms['listing_sha256'] == forms['inventory_sha256']
                else fetch.form('expand', month, forms['inventory_sha256']))
    archive = {'month': month, 'landing_sha256': digest(landing.raw), 'months_sha256': digest(months.raw),
               'listing_sha256': digest(listing.raw), 'inventory_sha256': digest(expanded.raw),
               'calendar_sha256': digest(calendar.raw)}
    if archive != forms:
        raise SourceFailure('trf5_diary_retained_archive_changed')
    entries = parse_inventory(listing, expanded, stamp.year, stamp.month)
    actions = [action for available, serial, action in entries if available == stamp and serial == proof['edition']]
    if len(actions) != 1:
        raise SourceFailure('trf5_diary_retained_edition_row_unverified')
    published = legal_day(stamp, read_calendar(calendar))
    if published is None or not window[0] <= published <= window[1]:
        raise SourceFailure('trf5_diary_retained_publication_date_unverified')
    pdf = fetch.form('edition', f'{stamp.isoformat()}:{proof["edition"]}', proof['pdf_sha256'], actions[0])
    edition, pages = _edition(pdf, stamp, proof['edition'], published, fetch.deadline)
    acts = [lead for lead in find_acts(pages, stamp) if lead['identity'] == evidence_item['identity']
            and lead['page'] == proof['page'] and 'reason' not in lead]
    if len(acts) != 1:
        raise SourceFailure('trf5_diary_retained_act_unverified')
    return edition, acts[0], archive


def replay_trf5_act(payload, evidence_item, bodies):
    """Replay the CNJ, archive/date, exact PDF page and opening proof before any catalog write."""
    matches = [proof for proof in payload['official_act_proofs']
               if proof.get('proof_id') == evidence_item['source']['proof_id']]
    if len(matches) != 1 or matches[0].get('type') != PROOF_TYPE:
        raise SourceFailure('trf5_diary_unique_act_proof_required')
    proof = matches[0]
    window = tuple(date.fromisoformat(day) for day in payload['window'])
    if len(window) != 2 or not 0 <= (window[1] - window[0]).days < MAX_WINDOW:
        raise SourceFailure('trf5_diary_checkpoint_window_unverified')
    fetch = _Retained(payload, bodies)
    home = _verify_scope(payload, fetch)
    edition, lead, archive = _verify_edition(evidence_item, proof, fetch, window, home)
    if sum(row == edition for row in payload['editions']) != 1:
        raise SourceFailure('trf5_diary_retained_edition_disagrees')
    fetch.bind_citations(proof['bridge'])
    opening, bridge = resolve_opening(lead, home, fetch)
    derived, binding = evidence(lead, edition, opening, bridge, archive)
    if derived != evidence_item or binding != proof:
        raise SourceFailure('trf5_diary_retained_act_disagrees')
    return derived
