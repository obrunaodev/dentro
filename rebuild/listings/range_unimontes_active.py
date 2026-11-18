"""Verify currently advertised permanent recruitments from the state university's own source."""
from datetime import date, datetime
import json
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from rebuild.blind.handoff_html import dates, normalized
from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.institutions.source import canonical, digest, source_url
from rebuild.listings.faculty_specialties import closed_specialties
from rebuild.listings.range_archive import read_archive_html
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_court_dspace import _RetainedCourtFetch, _link, _nodes_for, _text
from rebuild.listings.range_http import MIB, SourceFailure


_PROFILE = Path(__file__).with_name('range_sources.json')
_NUMBER = re.compile(r'0*([1-9][0-9]{0,3})/(20[0-9]{2})')
_DATE = r'\d{1,2} de [a-z]+ de 20\d{2}'
_WINDOW = re.compile(r'(\d{2}/\d{2}/20\d{2}) a (\d{2}/\d{2}/20\d{2})')
_TERMINAL = re.compile(r'\b(?:homolog\w*|suspens\w*|cancel\w*|revog\w*|anul\w*)\b')


def _scope(root, profile):
    hosts, institution = profile.get('hosts'), profile.get('institution')
    if (root != profile.get('institution_root') or not isinstance(hosts, list) or len(hosts) != 2
            or any(not isinstance(host, str) for host in hosts) or len(set(hosts)) != 2
            or source_url(root).hostname != hosts[0] or not isinstance(institution, dict)
            or any(not isinstance(institution.get(key), str) or not 1 <= len(institution[key]) <= limit
                   for key, limit in (('institution_id', 76), ('name', 160), ('government_heading', 160),
                                      ('heading_alias', 80), ('permanent_declaration', 350), ('jurisdiction_uf', 2)))
            or not re.fullmatch(r'institution:[a-f0-9]{64}', institution['institution_id'])):
        raise SourceFailure('dated_roster_authority_unqualified')
    for host in (*hosts, profile.get('registration_host')):
        if not isinstance(host, str) or source_url(f'https://{host}/').hostname != host:
            raise SourceFailure('dated_roster_host_unqualified')
    return hosts, institution


def _caption(response, caption, host):
    reader = read_archive_html(response)
    links = {_link(node, response.url) for node in reader.links if normalized(_text(node)) == caption}
    scoped = {url for url in links if urlsplit(url).hostname == host and not urlsplit(url).query}
    if len(scoped) != 1:
        raise SourceFailure('dated_roster_official_navigation_unverified')
    return scoped.pop()


def _navigate(fetch, response, caption, host):
    url = _caption(response, caption, host)
    returned = fetch(url, parent=response.url, limit=MIB)
    if returned.url.rstrip('/') != url.rstrip('/') or returned.status != 200:
        raise SourceFailure('dated_roster_official_navigation_redirect')
    return returned


def _closed_empty(response):
    reader = read_archive_html(response)
    headings = [normalized(_text(node)) for node in _nodes_for(reader, 'h2')]
    empty = [normalized(_text(node)) for node in _nodes_for(reader, 'h1')]
    if ('concursos encerrados' not in headings or empty.count('sem atualizacoes ate o momento') != 1
            or _nodes_for(reader, 'table') or any(_TERMINAL.search(normalized(_text(link))) for link in reader.links)):
        raise SourceFailure('dated_roster_terminal_register_unqualified')


def _rows(response, as_of, registration_host):
    reader = read_archive_html(response)
    tables = [table for table in _nodes_for(reader, 'table')
              if [normalized(_text(th)) for th in _nodes_for(reader, 'th', table)] ==
              ['edital', 'departamento', 'periodo de inscricao', 'inscricoes em']]
    if len(tables) != 1:
        raise SourceFailure('dated_roster_active_roster_unverified')
    entries = {}
    for row in _nodes_for(reader, 'tr', tables[0])[1:]:
        cells = _nodes_for(reader, 'td', row)
        if len(cells) != 4:
            raise SourceFailure('dated_roster_active_roster_row_unverified')
        number, department, span, _ = [_text(node) for node in cells]
        serial, period = _NUMBER.fullmatch(number), _WINDOW.fullmatch(span)
        links = _nodes_for(reader, 'a', cells[3])
        if serial is None or period is None or len(links) != 1 or serial.groups() in entries:
            raise SourceFailure('dated_roster_active_roster_identity_unverified')
        link = urlsplit(_link(links[0], response.url))
        if (link.hostname != registration_host or link.path != '/login'
                or parse_qs(link.query, keep_blank_values=True) != {'edital': [number.replace('/', '-')]}):
            raise SourceFailure('dated_roster_active_registration_target_unverified')
        start, end = [datetime.strptime(day, '%d/%m/%Y').date() for day in period.groups()]
        if start > end:
            raise SourceFailure('dated_roster_active_roster_date_unverified')
        entries[serial.groups()] = (department, span, start <= as_of <= end)
    return entries


def _documents(archive, serial, year):
    original, updates, tables = [], [], []
    exact = re.compile(rf'\bedital\s+(?:n[º°o.]?\s*)?0*{serial}(?:/{year})?(?![\d/])')
    reader = read_archive_html(archive)
    if any(node['attrs'].get('rel') == 'next' for node in reader.nodes):
        raise SourceFailure('dated_roster_recent_edital_index_incomplete')
    for node in reader.links:
        title = normalized(_text(node))
        if exact.search(title) is None:
            continue
        if _TERMINAL.search(title):
            raise SourceFailure('dated_roster_terminal_act_requires_review')
        match = re.fullmatch(rf'edital 0*{serial} – (.+?) – publicado em ({_DATE})(?: \(edicao extra\))?', title)
        change = re.match(rf'\d+[ªa] retificacao – edital 0*{serial} – publicad[oa] em ({_DATE})$', title)
        table = re.fullmatch(rf'ato complementar – edital 0*{serial} – quadro geral de vagas consolidado apos o '
                             rf'sorteio publico – publicado em ({_DATE})', title)
        if table:
            date_value, = dates(table[1])
            if date_value[:4] == year:
                tables.append((date_value, _link(node, archive.url)))
        if change is None and 'retificacao' in title:
            raise SourceFailure('dated_roster_current_retification_unverified')
        if match or change:
            stamp, = dates(match[2] if match else change[1])
            if stamp[:4] == year:
                if match:
                    original.append((stamp, _link(node, archive.url), match[1]))
                else:
                    updates.append((stamp, _link(node, archive.url)))
    if len(set(original)) != 1 or not updates:
        raise SourceFailure('dated_roster_original_or_current_retification_unverified')
    newest = [item for item in set(updates) if item[0] == max(stamp for stamp, _ in updates)]
    if len(newest) != 1:
        raise SourceFailure('dated_roster_current_retification_ambiguous')
    return original[0], newest[0], tables[0] if len(set(tables)) == 1 else None


def _pdf(fetch, archive, url, deadline):
    link = urlsplit(url)
    if (link.hostname != urlsplit(archive.url).hostname or not link.path.startswith('/wp-content/uploads/')
            or not link.path.lower().endswith('.pdf') or link.query):
        raise SourceFailure('dated_roster_pdf_origin_unverified')
    response = fetch(url, parent=archive.url, limit=8 * MIB)
    if response.url != url or response.headers.get('content-type', '').partition(';')[0] != 'application/pdf':
        raise SourceFailure('dated_roster_pdf_response_unverified')
    pages = _pdf_text(response.raw, deadline)
    if not 1 <= len(pages) <= 200 or not all(page.strip() for page in pages):
        raise SourceFailure('dated_roster_pdf_text_incomplete')
    return pages, digest(response.raw)


def _prove(fetch, archive, institution, serial, year, department, span, as_of, deadline):
    (published, url, named), (updated, update_url), table = _documents(archive, serial, year)
    if named.replace(' e do ', ' e ') != normalized(department).replace(' e do ', ' e '):
        raise SourceFailure('dated_roster_department_unverified')
    original, checksum = _pdf(fetch, archive, url, deadline)
    update, update_checksum = _pdf(fetch, archive, update_url, deadline)
    first = normalized(original[0][:12000])
    government, name, alias = (re.escape(normalized(institution[key]))
                               for key in ('government_heading', 'name', 'heading_alias'))
    heading = re.search(rf'^{government} edital de concurso publico da {name} '
                        rf'[-–] {alias} n[º°o.]?\s*0*{serial}/{year}, de ({_DATE})', first)
    if (heading is None or named not in first or normalized(institution['permanent_declaration']) not in first):
        raise SourceFailure('dated_roster_permanent_opening_unverified')
    signed, = dates(heading[1])
    newer_head = normalized(update[0][:2500])
    newer_text = ' '.join(normalized(page) for page in update[:5])
    exact_window = re.search(rf'\bperiodo d[ae] inscric(?:ao|oes) de {re.escape(span)}\b', newer_text)
    if (not signed <= published <= updated <= as_of.isoformat()
            or not re.search(rf'retificacao d[eo] edital n[º°o.]?\s*0*{serial}/{year}\b', newer_head)
            or exact_window is None or not re.search(r'\bestagio probatorio\b', newer_text)):
        raise SourceFailure('dated_roster_current_permanent_registration_unverified')
    issuer = institution['institution_id']
    act = {'identity': {'issuer_id': issuer, 'kind': 'edital', 'identifier': f'{serial}/{year}', 'signed_on': signed},
           'references': [], 'beneficiary': {'institution_id': issuer, 'name': institution['name'], 'level': 'state',
                'power': 'executive', 'jurisdiction_uf': institution['jurisdiction_uf'], 'jurisdiction_city': None},
           'lifecycle': 'edital_published', 'published_on': published,
           'source': {'url': url, 'document_digest': checksum, 'proof_id': digest(canonical(
               [url, checksum, update_url, update_checksum, named, span]))},
           'facts': {'it_status': 'unresolved', 'department': department, 'registration_window': span,
                     'retification_url': update_url, 'retification_digest': update_checksum}}
    if table is not None and published <= table[0] <= updated:
        try:
            closed, table_digest = _pdf(fetch, archive, table[1], deadline)
            status, areas = closed_specialties(closed, newer_text, serial, year)
        except (ValueError, OSError, TimeoutError):
            status, areas = 'unresolved', []
        if areas:
            act['source']['proof_id'] = digest(canonical([act['source']['proof_id'], table[1], table_digest, areas]))
            act['facts'].update(it_status=status, specialty_table_url=table[1], specialty_table_digest=table_digest,
                                specialty_table=areas)
    validate_evidence(act)
    return act


def _observed_on(fetch, roster):
    checksum = digest(roster.raw)
    captured = [datetime.fromisoformat(row['retrieved_at']) for row in fetch.receipts
                if row['url'] == roster.url and row['method'] == 'GET' and row['status'] == 200
                and row['sha256'] == checksum]
    days = {value.astimezone(ZoneInfo('America/Sao_Paulo')).date() for value in captured if value.tzinfo is not None}
    if len(days) != 1 or len(captured) != 1:
        raise SourceFailure('dated_roster_observation_date_unqualified')
    return days.pop()


def _availability(act, roster, terminal, observed_on):
    original = {key: act['source'][key] for key in ('url', 'document_digest')}
    observation = {'identity': act['identity'], 'source_identity': {**original, 'official_gazette_url': None},
                   'observation_source': {'url': roster.url, 'document_digest': digest(roster.raw)},
                   'observed_on': observed_on.isoformat(), 'state': 'ongoing',
                   'reason': 'official_portal_active_membership'}
    proof = digest(canonical([observation, act['source']['proof_id'], terminal.url, digest(terminal.raw)]))
    return {**observation, 'proof_id': proof}


def scan_unimontes(root, window, fetch, profile, deadline, *, member_target=None, registration_only=False):
    """Read university navigation, current registration and terminal status before qualifying bytes."""
    hosts, institution = _scope(root, profile)
    result = {'editions': [], 'publications': [], 'gaps': [], 'official_acts': [],
              'official_act_availability': [], 'archive_coverage': []}
    home = fetch(root, limit=MIB)
    if home.url != root:
        raise SourceFailure('dated_roster_authority_redirect')
    index = _navigate(fetch, home, 'editais', hosts[0])
    archive = _navigate(fetch, index, 'acesso - editais', hosts[1])
    roster = _navigate(fetch, archive, 'inscricoes abertas', hosts[1])
    closed = _navigate(fetch, archive, 'concursos encerrados', hosts[1])
    _closed_empty(closed)
    observed_on = _observed_on(fetch, roster)
    # The diary window can end before this institutional check. Only the retained
    # roster retrieval date establishes when its registration status was observed.
    entries = _rows(roster, observed_on, profile['registration_host'])
    if len(entries) > 32:
        raise SourceFailure('dated_roster_active_roster_budget')
    result['archive_coverage'].append({'kind': 'active_index_roster', 'state': 'inscricoes abertas',
                                       'listed': len(entries), 'url': roster.url, 'sha256': digest(roster.raw)})
    for (serial, year), (department, span, currently_open) in entries.items():
        if member_target:
            continue
        if not currently_open:
            # An elapsed filing window does not establish closure of the contest.
            continue
        try:
            act = _prove(fetch, archive, institution, serial, year, department, span, observed_on, deadline)
        except (ValueError, OSError, TimeoutError) as error:
            result['gaps'].append({'url': archive.url, 'reason': str(error)[:240]})
            continue
        result['official_acts'].append(act)
        result['official_act_availability'].append(_availability(act, roster, closed, observed_on))
    if profile.get('ongoing_caption') and not registration_only:
        from rebuild.listings.range_department_roster import prove_member, roster_members
        ongoing = _navigate(fetch, archive, profile['ongoing_caption'], hosts[1])
        day = _observed_on(fetch, ongoing)
        if day != observed_on:
            raise SourceFailure('ongoing_roster_day_changed')
        members = roster_members(ongoing)
        result['archive_coverage'].append({'kind': 'ongoing_department_roster', 'listed': len(members),
                                           'url': ongoing.url, 'sha256': digest(ongoing.raw)})
        known = {tuple(act['identity']['identifier'].split('/')) for act in result['official_acts']}
        for name, url in members.items():
            if member_target and url != member_target:
                continue
            try:
                act = prove_member(fetch, ongoing, name, url, institution, day, deadline, known)
                if act is not None:
                    result['official_acts'].append(act)
                    result['official_act_availability'].append(_availability(act, ongoing, closed, day))
                    if act['facts'].get('specialty_qualification') == 'attachment_unverified':
                        result['gaps'].append({'url': url, 'reason': 'ongoing_specialty_attachment_unverified'})
            except (ValueError, OSError, TimeoutError) as error:
                result['gaps'].append({'url': url, 'reason': str(error)[:240]})
    return result


def replay_unimontes(result, directory, *, profiles_path=_PROFILE, availability=False):
    """Recompute admissions using trusted profile configuration and retained source bytes."""
    profiles = json.loads(profiles_path.read_bytes())['profiles']
    profile = profiles.get(result['root']['id'])
    if profile is None or profile.get('protocol') != 'dated-registration-roster':
        raise SourceFailure('dated_roster_replay_profile_unqualified')
    window = tuple(date.fromisoformat(day) for day in result['window'])
    with tempfile.TemporaryDirectory(prefix='dentro-dated-roster-replay-') as temporary:
        fetch = _RetainedCourtFetch(result['requests'], directory.resolve(), Path(temporary), profile['hosts'])
        has_departments = any(r.get('kind') == 'ongoing_department_roster' for r in result['archive_coverage'])
        replay = scan_unimontes(result['root_url'], window, fetch, profile, time.monotonic() + 100,
                                registration_only=not has_departments)
    inspected = ('official_acts', 'official_act_availability', 'archive_coverage')
    if any(result[key] != replay[key] for key in inspected):
        raise SourceFailure('dated_roster_replay_observation_mismatch')
    return replay['official_act_availability' if availability else 'official_acts']


def replay_roster_item(result, directory, ordinal, *, availability=False):
    """Requalify the selected item through its own official directory chain."""
    profile = json.loads(_PROFILE.read_bytes())['profiles'][result['root']['id']]
    key = 'official_act_availability' if availability else 'official_acts'
    expected = result[key][ordinal]
    matches = [act for act in result['official_acts'] if act['identity'] == expected['identity']]
    if len(matches) != 1 or profile.get('protocol') != 'dated-registration-roster':
        raise SourceFailure('dated_roster_replay_item_ambiguous')
    target = matches[0]['facts'].get('department_index_url')
    window = tuple(date.fromisoformat(day) for day in result['window'])
    with tempfile.TemporaryDirectory(prefix='dentro-roster-item-') as work:
        fetch = _RetainedCourtFetch(result['requests'], directory.resolve(), Path(work), profile['hosts'])
        replay = scan_unimontes(result['root_url'], window, fetch, profile, time.monotonic() + 100,
                                member_target=target, registration_only=target is None)
    rows = [row for row in replay[key] if row['identity'] == expected['identity']]
    if rows != [expected]:
        raise SourceFailure('dated_roster_replay_observation_mismatch')
    return rows[0]
