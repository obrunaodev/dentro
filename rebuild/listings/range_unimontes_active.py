"""Verify currently advertised permanent recruitments from the state university's own source."""
from datetime import date, datetime
import json
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from rebuild.core.text import dates, normalized
from rebuild.events.act_snapshots_evidence import act_key, validate_evidence
from rebuild.core.encoding import canonical, digest
from rebuild.core.urls import source_url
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
_TERMINAL_NUMBER = re.compile(r'\bedital\s+(?:n\.?[º°o]?\s*)?0*([1-9]\d{0,3})(?:\s*/\s*(20\d{2}))?(?![\d/]|\s*/)')
_TERMINAL_FULL_NUMBER = re.compile(r'(?<![\d/])0*([1-9]\d{0,3})\s*/\s*(20\d{2})(?![\d/])')
_TERMINAL_DEPARTMENT = re.compile(r'\b(departamento\s+[a-z][a-z ,]{1,159}?)(?=\s*[-–—:;()]|$)')
_TERMINAL_INTERMEDIATE = re.compile(r'\b(?:em andamento|inscricoes (?:abertas|encerradas)|anulacao de sorteio|'
                                    r'nao (?:homologad\w*|encerrad\w*|cancelad\w*)|'
                                    r'homologacao d[ao]s? (?:inscric\w*|isenc\w*))\b')
_TERMINAL_HEADING = 'concursos encerrados'
_TERMINAL_EMPTY = 'sem atualizacoes ate o momento'
_TERMINAL_INVALID = 'dated_roster_terminal_register_unqualified'
UNIMONTES_ROOT = 'https://unimontes.br/'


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
    _require_closed_empty(reader)


def _require_closed_empty(reader):
    headings = [normalized(_text(node)) for node in _nodes_for(reader, 'h2')]
    empty = [normalized(_text(node)) for node in _nodes_for(reader, 'h1')]
    if (_TERMINAL_HEADING not in headings or empty.count(_TERMINAL_EMPTY) != 1
            or _nodes_for(reader, 'table') or any(_TERMINAL.search(normalized(_text(link))) for link in reader.links)):
        raise SourceFailure(_TERMINAL_INVALID)


def _terminal_rows(reader):
    excluded = ('nav', 'header', 'footer', 'a')
    headings = [i for i, node in enumerate(reader.nodes) if node['tag'] == 'h2'
                and normalized(_text(node)) == _TERMINAL_HEADING and not _nodes_for(reader, 'a', node)
                and not any(parent['tag'] in excluded for parent in node['parents'])]
    if len(headings) != 1:
        raise SourceFailure(_TERMINAL_INVALID)
    heading = reader.nodes[headings[0]]
    # The portal repeats its heading as a navigation link and renders its footer outside the page layout.
    layout = next((parent for parent in reversed(heading['parents']) if parent['tag'] == 'main'
                   or parent['attrs'].get('data-elementor-type') == 'wp-page'), None)
    tags = {'tr', 'li', 'a', 'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'div'}
    wrappers = {id(parent) for node in reader.nodes if node['tag'] in tags
                for parent in node['parents'] if parent['tag'] == 'div'}
    rows, row_ids = [], set()
    for node in reader.nodes[headings[0] + 1:]:
        if layout is not None and not any(parent is layout for parent in node['parents']):
            break
        if any(parent['tag'] in excluded or id(parent) in row_ids for parent in node['parents']):
            continue
        tag = node['tag']
        if tag in ('iframe', 'form', 'button') or 'onclick' in node['attrs']:
            raise SourceFailure(_TERMINAL_INVALID)
        if tag not in tags or tag == 'div' and id(node) in wrappers:
            continue
        if _text(node) or tag in ('tr', 'li'):
            rows.append(node)
            row_ids.add(id(node))
    return rows


def _terminal_entry(reader, row, response):
    cells = _nodes_for(reader, 'td', row)
    if row['tag'] == 'tr' and not cells and _nodes_for(reader, 'th', row):
        return None
    labels = [normalized(_text(cell)) for cell in cells or [row]]
    identity = set()
    for label in labels:
        number = _NUMBER.fullmatch(label)
        references = {m.groups() for m in _TERMINAL_NUMBER.finditer(label)}
        if references:
            references.update(m.groups() for m in _TERMINAL_FULL_NUMBER.finditer(label))
        identity.update([number.groups()] if number else references)
    departments = {_department(m[1]) for label in labels for m in _TERMINAL_DEPARTMENT.finditer(label)}
    if len(identity) > 1 or len(departments) > 1 or not (identity or departments):
        raise SourceFailure(_TERMINAL_INVALID)
    links = [row] if row['tag'] == 'a' else _nodes_for(reader, 'a', row)
    for link in links:
        url = _link(link, response.url, host=urlsplit(response.url).hostname)
        if urlsplit(url).query or url == response.url:
            raise SourceFailure(_TERMINAL_INVALID)
    serial, year = next(iter(identity), (None, None))
    return serial, year, next(iter(departments), None), not any(_TERMINAL_INTERMEDIATE.search(l) for l in labels)


def _terminal_register(response):
    reader = read_archive_html(response)
    if any('next' in node['attrs'].get('rel', '').split() for node in reader.nodes):
        raise SourceFailure(_TERMINAL_INVALID)
    rows = _terminal_rows(reader)
    if len(rows) == 1 and normalized(_text(rows[0])) == _TERMINAL_EMPTY:
        _require_closed_empty(reader)
        return []
    if not 1 <= len(rows) <= 128:
        raise SourceFailure(_TERMINAL_INVALID)
    entries = [_terminal_entry(reader, row, response) for row in rows]
    entries = [entry for entry in entries if entry is not None]
    if not entries:
        raise SourceFailure(_TERMINAL_INVALID)
    return entries


def _department(name):
    return normalized(name).replace(' e do ', ' e ')


def _terminal_status(entries, serial, year, department):
    department = _department(department)
    statuses = set()
    for number, edition, listed_department, decisive in entries:
        if number is not None and number != serial or edition is not None and edition != year:
            continue
        if number is None and not (department == listed_department or department.startswith(listed_department + ' ')
                                   or listed_department.startswith(department + ' ')):
            continue
        exact_department = listed_department is None or department == listed_department
        statuses.add('confirmed' if number and edition and exact_department and decisive else 'ambiguous')
    if statuses:
        return 'confirmed' if statuses == {'confirmed'} else 'ambiguous'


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
    if _department(named) != _department(department):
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


def _observed_on(fetch, roster, *, parent=None):
    checksum = digest(roster.raw)
    captured = [datetime.fromisoformat(row['retrieved_at']) for row in fetch.receipts
                if row['url'] == roster.url and row['method'] == 'GET' and row['status'] == 200
                and (parent is None or row.get('parent', parent) == parent)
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


def roster_anchor(act):
    """Store the original and its department for later terminal checks against a published opening."""
    return {'identity': act['identity'], 'department': _department(act['facts']['department']),
            'source_identity': {'url': act['source']['url'], 'document_digest': act['source']['document_digest'],
                                'official_gazette_url': None}}


def _prior_openings(anchors, institution, archive):
    from rebuild.listings.range_active_availability import MAX_ANCHORS

    if not isinstance(anchors, (list, tuple)) or len(anchors) > MAX_ANCHORS:
        raise SourceFailure('dated_roster_prior_anchors_unqualified')
    act_keys = set()
    for anchor in anchors:
        if not isinstance(anchor, dict) or set(anchor) != {'identity', 'source_identity', 'department'}:
            raise SourceFailure('dated_roster_prior_anchors_unqualified')
        identity, source, department = (anchor[key] for key in ('identity', 'source_identity', 'department'))
        key = act_key(identity)
        if not isinstance(source, dict) or set(source) != {'url', 'document_digest', 'official_gazette_url'}:
            raise SourceFailure('dated_roster_prior_anchors_unqualified')
        url = source_url(source['url'])
        if (key in act_keys or identity['issuer_id'] != institution['institution_id'] or identity['kind'] != 'edital'
                or _NUMBER.fullmatch(identity['identifier']) is None
                or not isinstance(department, str) or not 1 <= len(department) <= 180 or _department(department) != department
                or source['official_gazette_url'] is not None or not isinstance(source['document_digest'], str)
                or not re.fullmatch('[a-f0-9]{64}', source['document_digest'])
                or url.hostname != urlsplit(archive.url).hostname or url.query
                or not url.path.startswith('/wp-content/uploads/') or not url.path.lower().endswith('.pdf')):
            raise SourceFailure('dated_roster_prior_anchors_unqualified')
        act_keys.add(key)
    return anchors


def _withheld_observations(anchors, entries, closed, observed_on, *, gaps=None):
    from rebuild.listings.range_active_availability import availability

    confirmed = {}
    for anchor in anchors:
        identity = anchor['identity']
        serial, year = _NUMBER.fullmatch(identity['identifier']).groups()
        if (observed_on >= date.fromisoformat(identity['signed_on'])
                and _terminal_status(entries, serial, year, anchor['department']) == 'confirmed'):
            confirmed.setdefault((serial, year), []).append(anchor)
    if gaps is not None:
        for (serial, year), matches in confirmed.items():
            if len(matches) > 1:
                gaps.append({'url': closed.url, 'identifier': f'{serial}/{year}',
                             'reason': 'dated_roster_terminal_opening_ambiguous'})
    source = {'url': closed.url, 'document_digest': digest(closed.raw)}
    return [availability(matches[0], observed_on.isoformat(), source, 'withheld',
                         'official_portal_terminal_caption_conflict')
            for matches in confirmed.values() if len(matches) == 1]


def _archive(fetch, root, hosts):
    home = fetch(root, limit=MIB)
    if home.url != root:
        raise SourceFailure('dated_roster_authority_redirect')
    index = _navigate(fetch, home, 'editais', hosts[0])
    return _navigate(fetch, index, 'acesso - editais', hosts[1])


def _skip_terminal(result, entries, closed, serial, year, department):
    status = _terminal_status(entries, serial, year, department)
    if status:
        result['gaps'].append({'url': closed.url, 'identifier': f'{serial}/{year}', 'department': department,
                               'reason': f'dated_roster_terminal_entry_{status}'})
    return status is not None


def _read_registrations(result, fetch, archive, roster, closed, terminal, institution, entries, observed_on,
                        deadline, registration_target):
    for (serial, year), (department, span, currently_open) in entries.items():
        # An elapsed filing window does not establish closure of the contest.
        if not currently_open or registration_target not in (None, (serial, year)):
            continue
        if _skip_terminal(result, terminal, closed, serial, year, department):
            continue
        try:
            act = _prove(fetch, archive, institution, serial, year, department, span, observed_on, deadline)
        except (ValueError, OSError, TimeoutError) as error:
            result['gaps'].append({'url': archive.url, 'reason': str(error)[:240]})
            continue
        result['official_acts'].append(act)
        result['official_act_availability'].append(_availability(act, roster, closed, observed_on))


def _read_departments(result, fetch, ongoing, closed, terminal, institution, day, deadline, member_target, *,
                      amendment_window, amendment_version, amendment_target):
    from rebuild.listings.range_department_amendments import read_amendments
    from rebuild.listings.range_department_roster import prove_member, roster_members

    members = roster_members(ongoing)
    result['archive_coverage'].append({'kind': 'ongoing_department_roster', 'listed': len(members),
                                       'url': ongoing.url, 'sha256': digest(ongoing.raw)})
    openings = []
    known = {tuple(act['identity']['identifier'].split('/')) for act in result['official_acts']}
    for name, url in members.items():
        if member_target and url != member_target:
            continue
        try:
            opening = prove_member(fetch, ongoing, name, url, institution, day, deadline, known,
                                   qualify_specialty=amendment_target is None)
            if opening is None:
                continue
            act = opening.act
            serial, year = _NUMBER.fullmatch(act['identity']['identifier']).groups()
            if _skip_terminal(result, terminal, closed, serial, year, act['facts']['department']):
                continue
            openings.append(opening)
            if amendment_target is not None:
                continue
            result['official_acts'].append(act)
            result['official_act_availability'].append(_availability(act, ongoing, closed, day))
            if act['facts'].get('specialty_qualification') == 'attachment_unverified':
                result['gaps'].append({'url': url, 'reason': 'ongoing_specialty_attachment_unverified'})
        except (ValueError, OSError, TimeoutError) as error:
            result['gaps'].append({'url': url, 'reason': str(error)[:240]})
    if amendment_window is not None:
        result['department_amendments_version'] = amendment_version
        # Append after the existing openings so their receipt ordinals keep their meaning.
        for opening in openings:
            read_amendments(result, fetch, opening, institution, amendment_window, day, deadline,
                            version=amendment_version, target=amendment_target)


def _current_roster(result, fetch, archive, terminal_day, profile):
    roster = _navigate(fetch, archive, 'inscricoes abertas', profile['hosts'][1])
    day = _observed_on(fetch, roster, parent=archive.url)
    if terminal_day is not None and day != terminal_day:
        raise SourceFailure('dated_roster_terminal_day_changed')
    # The diary window can end before this institutional check. The retained
    # retrieval date establishes when the registration status was observed.
    entries = _rows(roster, day, profile['registration_host'])
    if len(entries) > 32:
        raise SourceFailure('dated_roster_active_roster_budget')
    result['archive_coverage'].append({'kind': 'active_index_roster', 'state': 'inscricoes abertas',
                                       'listed': len(entries), 'url': roster.url, 'sha256': digest(roster.raw)})
    return roster, day, entries


def scan_unimontes(root, window, fetch, profile, deadline, *, member_target=None, registration_only=False,
                   registration_target=None, anchors=(), amendment_version=2, amendment_target=None):
    """Read university navigation, current registration and terminal status before qualifying bytes."""
    hosts, institution = _scope(root, profile)
    result = {'editions': [], 'publications': [], 'gaps': [], 'official_acts': [],
              'official_act_availability': [], 'archive_coverage': []}
    archive = _archive(fetch, root, hosts)
    closed = _navigate(fetch, archive, _TERMINAL_HEADING, hosts[1])
    terminal = _terminal_register(closed)
    terminal_day = _record_terminal(result, fetch, archive, closed, terminal, anchors, institution)
    try:
        roster, observed_on, entries = _current_roster(result, fetch, archive, terminal_day, profile)
    except (ValueError, OSError) as error:
        if not result['official_act_availability']:
            raise
        result['gaps'].append({'url': archive.url, 'reason': str(error)[:240]})
        return result
    if not member_target:
        _read_registrations(result, fetch, archive, roster, closed, terminal, institution, entries, observed_on,
                            deadline, registration_target)
    if profile.get('ongoing_caption') and not registration_only:
        try:
            ongoing = _navigate(fetch, archive, profile['ongoing_caption'], hosts[1])
            day = _observed_on(fetch, ongoing, parent=archive.url)
            if day != observed_on:
                raise SourceFailure('ongoing_roster_day_changed')
            _read_departments(result, fetch, ongoing, closed, terminal, institution, day, deadline, member_target,
                              amendment_window=window if amendment_version else None,
                              amendment_version=amendment_version, amendment_target=amendment_target)
        except (ValueError, OSError) as error:
            if not any(row['state'] == 'withheld' for row in result['official_act_availability']):
                raise
            result['gaps'].append({'url': archive.url, 'reason': str(error)[:240]})
    return result


def _record_terminal(result, fetch, archive, closed, terminal, anchors, institution):
    _prior_openings(anchors, institution, archive)
    if anchors:
        result['active_index_prior_anchors'] = list(anchors)
    if not terminal:
        return None
    day = _observed_on(fetch, closed, parent=archive.url)
    result['archive_coverage'].append({'kind': 'terminal_contest_roster', 'listed': len(terminal),
                                       'url': closed.url, 'sha256': digest(closed.raw)})
    unresolved = sum(not (serial and year and decisive) for serial, year, _, decisive in terminal)
    if unresolved:
        result['gaps'].append({'url': closed.url, 'count': unresolved, 'reason': 'dated_roster_terminal_entries_unresolved'})
    result['official_act_availability'].extend(_withheld_observations(anchors, terminal, closed, day, gaps=result['gaps']))
    return day


def replay_unimontes(result, directory, *, profiles_path=_PROFILE, availability=False):
    """Recompute admissions using trusted profile configuration and retained source bytes."""
    profiles = json.loads(profiles_path.read_bytes())['profiles']
    profile = profiles.get(result['root']['id'])
    if profile is None or profile.get('protocol') != 'dated-registration-roster':
        raise SourceFailure('dated_roster_replay_profile_unqualified')
    window = tuple(date.fromisoformat(day) for day in result['window'])
    version = result.get('department_amendments_version')
    if version not in (None, 1, 2):
        raise SourceFailure('dated_roster_replay_version_unqualified')
    # A sealed receipt must be replayed under the rules that originally produced it.
    with tempfile.TemporaryDirectory(prefix='dentro-dated-roster-replay-') as temporary:
        fetch = _RetainedCourtFetch(result['requests'], directory.resolve(), Path(temporary), profile['hosts'])
        has_departments = any(r.get('kind') == 'ongoing_department_roster' for r in result['archive_coverage'])
        replay = scan_unimontes(result['root_url'], window, fetch, profile, time.monotonic() + 100,
                                registration_only=not has_departments, anchors=result.get('active_index_prior_anchors', ()),
                                amendment_version=version)
    inspected = ('official_acts', 'official_act_availability', 'archive_coverage')
    if any(result[key] != replay[key] for key in inspected):
        raise SourceFailure('dated_roster_replay_observation_mismatch')
    return replay['official_act_availability' if availability else 'official_acts']


def replay_roster_item(result, directory, ordinal, *, availability=False):
    """Requalify the selected item through its own official directory chain."""
    profile = json.loads(_PROFILE.read_bytes())['profiles'][result['root']['id']]
    key = 'official_act_availability' if availability else 'official_acts'
    expected = result[key][ordinal]
    if profile.get('protocol') != 'dated-registration-roster':
        raise SourceFailure('dated_roster_replay_item_ambiguous')
    with tempfile.TemporaryDirectory(prefix='dentro-roster-item-') as work:
        fetch = _RetainedCourtFetch(result['requests'], directory.resolve(), Path(work), profile['hosts'],
                                    selected_edges_only=True)
        if availability and expected['state'] == 'withheld':
            rows = _replay_withheld(result, profile, fetch)
        elif not availability and expected['identity']['kind'] == 'retificacao':
            rows = _replay_amendment(result, profile, fetch, expected)
        else:
            rows = _replay_opening(result, profile, fetch, key, expected['identity'])
        fetch.require_unambiguous_reads()
    rows = [row for row in rows if row['identity'] == expected['identity']]
    if rows != [expected]:
        raise SourceFailure('dated_roster_replay_observation_mismatch')
    return rows[0]


def _replay_opening(result, profile, fetch, key, identity):
    matches = [act for act in result['official_acts'] if act['identity'] == identity]
    number = _NUMBER.fullmatch(identity['identifier'])
    if len(matches) != 1 or number is None:
        raise SourceFailure('dated_roster_replay_item_ambiguous')
    target = matches[0]['facts'].get('department_index_url')
    window = tuple(date.fromisoformat(day) for day in result['window'])
    replay = scan_unimontes(result['root_url'], window, fetch, profile, time.monotonic() + 100,
                            member_target=target, registration_only=target is None, registration_target=number.groups(),
                            amendment_version=None)
    return replay[key]


def _replay_amendment(result, profile, fetch, expected):
    target = expected['facts'].get('department_index_url')
    version = result.get('department_amendments_version')
    if (version not in (1, 2) or not isinstance(target, str) or not target):
        raise SourceFailure('dated_roster_replay_item_ambiguous')
    window = tuple(date.fromisoformat(day) for day in result['window'])
    replay = scan_unimontes(result['root_url'], window, fetch, profile, time.monotonic() + 100,
                            member_target=target, amendment_version=version, amendment_target=expected['source']['url'])
    return replay['official_acts']


def _replay_withheld(result, profile, fetch):
    root = result['root_url']
    hosts, institution = _scope(root, profile)
    archive = _archive(fetch, root, hosts)
    closed = _navigate(fetch, archive, _TERMINAL_HEADING, hosts[1])
    entries = _terminal_register(closed)
    anchors = _prior_openings(result['active_index_prior_anchors'], institution, archive)
    return _withheld_observations(anchors, entries, closed, _observed_on(fetch, closed, parent=archive.url))
