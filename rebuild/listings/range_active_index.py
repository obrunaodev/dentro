"""Discover active-first public recruitment candidates from reviewed institution indexes."""
from datetime import date, datetime, timezone
import json
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import quote, urlencode, urlsplit
from zoneinfo import ZoneInfo

from rebuild.core.text import dates, normalized
from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.core.encoding import canonical, digest
from rebuild.listings import daily_bh_gazette
from rebuild.listings.range_active_availability import availability, index_anchors, pbh_anchors
from rebuild.listings.range_archive import _in_scope, _nav_target, read_archive_html
from rebuild.listings.range_court_dspace import _RetainedCourtFetch, _link, _nodes_for, _one, _text
from rebuild.listings.range_content import _pdf_text
from rebuild.transport.http import MIB, SourceFailure
from rebuild.transport.bodies import retain
from rebuild.listings.range_ibgp_status import official_status
from rebuild.listings.range_mg_gallery import gallery_rows, recover_gallery
from rebuild.listings.range_pbh_recruitment import (ARCHIVE, DOM_ACT, HOME, MODE, MODALITIES, PORTAL_PDF, STATUS,
                                                    _detail, _get, _index)
from rebuild.listings.range_registry import verified_members


MAX_CANDIDATES = 32
RECENT_EVERY_DAY = 8
PUBLIC_NOTICE = re.compile(r'^edital (?:de abertura )?([a-z][a-z /-]+?)\s+n[º°o.]?\s*(\d{1,6})/(20\d\d)\.?$')
TERMINAL = re.compile(r'\b(?:homologacao (?:do )?resultado final|homologa(?:cao)? (?:o )?concurso|'
                      r'(?:suspensao|cancelamento|anulacao|revogacao) do (?:concurso|edital)|'
                      r'torna sem efeito o (?:concurso|edital))\b')
PARTIAL_RESULT = re.compile(r'\bresultado final d[aoe]s? (?:inscricoes|isencao|pedido|prova|etapa|recurso)')
EDITAL = re.compile(r'\bedital (?:[a-z]{2,20} )?n[º°o.]?\s*0*(\d{1,6})/(20\d\d)\b')
PLAIN_EDITAL = re.compile(r'\bedital (?:[a-z]{2,20} )?(?:n[º°o.]?\s*)?0*(\d{1,6})/(20\d\d)\b')


def _notice_identity(title, *, allow_plain=False):
    pattern = PLAIN_EDITAL if allow_plain else EDITAL
    found = {f'{int(number)}/{year}' for number, year in pattern.findall(normalized(title))}
    return found.pop() if len(found) == 1 else None


def _single_caption(reader, base, caption, scope):
    targets = {_link(node, base) for node in reader.links if normalized(_text(node)) == normalized(caption)}
    matches = {url for url in targets if _in_scope(url, scope)}
    if len(matches) != 1:
        raise SourceFailure('active_index_navigation_unverified')
    return matches.pop()


def _pbh_inventory(root, fetch, result, window, anchors, roster_version):
    if root != HOME:
        raise SourceFailure('active_pbh_root_unverified')
    homepage = fetch(root)
    archive = _get(fetch, _nav_target(homepage, ARCHIVE), homepage.url)
    reader = read_archive_html(archive)
    select = _one(reader, 'select[name=' + STATUS + ']')
    states = {normalized(_text(node)): node['attrs'].get('value') for node in _nodes_for(reader, 'option', select)}
    active = ('novos processos seletivos', 'em andamento')
    finished = 'homologados'
    if any(not states.get(label, '').isdigit() for label in (*active, finished)):
        raise SourceFailure('active_pbh_filters_unverified')
    locations, rosters = set(), []
    for phase in (*active, finished):
        query = urlencode({MODE: MODALITIES[0], STATUS: states[phase]})
        view = _get(fetch, archive.url + '?' + query, archive.url)
        rows = _index(view, MODALITIES[0], status=states[phase])
        if locations.intersection(rows):
            raise SourceFailure('active_pbh_status_conflict')
        locations.update(rows)
        result['archive_coverage'].append({'kind': 'active_index_roster', 'state': phase, 'listed': len(rows),
                                           'url': view.url, 'sha256': digest(view.raw)})
        rosters.append((phase, view, rows))
    capture_day = None
    if roster_version >= 4:
        sources = [{'url': view.url, 'sha256': digest(view.raw)} for _, view, _ in rosters]
        capture_day = _status_date({'receipts': sources}, fetch.receipts)
    # A historical discovery window can precede a closure observed by the current portal check.
    through = date.fromisoformat(capture_day) if capture_day else window[1]
    _, finished_view, finished_rows = rosters[-1]
    for url, (_, title) in finished_rows.items():
        anchor = anchors.get(url)
        if anchor and _notice_identity(title) == anchor['identity']['identifier']:
            _record_availability(result, fetch, anchor, finished_view.url, digest(finished_view.raw), 'withheld',
                                 'official_portal_homologados_membership')
    for phase, view, rows in rosters[:-1]:
        batch = list(rows.items())
        if roster_version >= 2 and len(batch) > MAX_CANDIDATES:
            batch.sort()
            cycles = (len(batch) + MAX_CANDIDATES - 1) // MAX_CANDIDATES
            start = window[1].toordinal() % cycles * MAX_CANDIDATES
            batch = batch[start:]
        for url, (issuer, title) in batch[:MAX_CANDIDATES]:
            try:
                detail, attachments = _detail(fetch, url, view.url, MODALITIES[0], issuer, (date(1900, 1, 1), through),
                                              current_registration=roster_version >= 3)
                if capture_day is not None:
                    observed = _status_date({'receipts': [{'url': url, 'sha256': detail['sha256']}]}, fetch.receipts)
                    if observed != capture_day:
                        raise SourceFailure('active_pbh_history_day_conflict')
                    detail['closure_observed_on'] = observed
            except (ValueError, OSError) as error:
                result['gaps'].append({'reason': str(error)[:240], 'url': url})
                continue
            yield {'title': title, 'url': url, 'listing_url': view.url, 'issuer_route': issuer,
                   'listed_phase': phase, 'detail': dict(detail, publication_date=detail['publication_date'].isoformat()),
                   'attachments': attachments}
        if len(rows) > MAX_CANDIDATES:
            result['gaps'].append({'reason': 'active_index_candidate_budget', 'url': view.url})


def _mg_archive(root, fetch, profile):
    from rebuild.listings.range_member_archive import _listed_homepage

    directory = fetch(root)
    mapping = profile['institution_directory']
    members = verified_members(directory, mapping['directory'])
    urls = [row['url'] for row in members if row['name'] == mapping['member_label']]
    if len(urls) != 1:
        raise SourceFailure('active_mg_directory_member_unverified')
    institution = fetch(urls[0], parent=directory.url)
    home = _listed_homepage(institution, mapping['member_discovery'])
    homepage = fetch(home, parent=institution.url)
    scope = profile['institution_scope']
    if homepage.url != scope:
        raise SourceFailure('active_mg_home_scope_unverified')
    target = _single_caption(read_archive_html(homepage), homepage.url, 'Concursos Públicos', scope)
    return _get(fetch, target, homepage.url)


def _mg_gallery(response, scope):
    reader = read_archive_html(response)
    rows = gallery_rows(reader, scope, response)
    pagination = bool(_nodes_for(reader, 'ul.js-pager__items') or _nodes_for(reader, 'a[rel=next]'))
    if not rows:
        raise SourceFailure('active_mg_document_listing_empty_unverified')
    return rows, pagination


def _mg_candidate_list(archive, scope, through, gaps):
    candidates = {}
    for node in read_archive_html(archive).links:
        title = _text(node)
        identity = PUBLIC_NOTICE.fullmatch(normalized(title))
        if identity is None or int(identity[3]) > through:
            continue
        url = _link(node, archive.url)
        if url.partition('?')[0] != scope + '/busca-documentos':
            gaps.append({'reason': 'active_mg_candidate_portal_unqualified', 'url': url})
            continue
        # Legacy editorial links contain quoted text and literal accents in the query.
        parts = urlsplit(url)
        url = parts._replace(query=quote(parts.query, safe="!$&'()*+,-./:;=?@_%~")).geturl()
        if identity.groups() in candidates and candidates[identity.groups()] != (title, url):
            raise SourceFailure('active_mg_candidate_identity_ambiguous')
        candidates[identity.groups()] = title, url
    # Portal labels can stay open across years. Take recent cohorts first while preserving omitted coverage.
    ordered = sorted(candidates, key=lambda key: int(key[2]), reverse=True)
    return [candidates[key] for key in ordered]


def _mg_inventory(root, fetch, profile, result, window):
    archive = _mg_archive(root, fetch, profile)
    scope = profile['institution_scope']
    candidates = _mg_candidate_list(archive, scope, window[1].year, result['gaps'])
    result['archive_coverage'].append({'kind': 'active_index_roster', 'state': 'numbered_edital_candidates',
                                       'listed': len(candidates), 'url': archive.url, 'sha256': digest(archive.raw)})
    batch = _mg_candidate_batch(candidates, window[1])
    reference = None
    for title, url in batch:
        try:
            try:
                response = _get(fetch, url, archive.url)
            except SourceFailure as error:
                response = recover_gallery(fetch, url, scope, reference, error)
            attachments, pagination = _mg_gallery(response, scope)
        except (ValueError, OSError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'url': url})
            continue
        if response.url == url and reference is None:
            reference = response
        item = {'title': title, 'url': response.url, 'listing_url': archive.url, 'listed_phase': None,
                'attachments': attachments, 'pagination': pagination, 'current_activity': 'unverified'}
        if response.url != url:
            item['archive_link_url'] = url
        yield item
    if len(candidates) > len(batch):
        result['gaps'].append({'reason': 'active_index_candidate_budget', 'url': archive.url,
                               'unvisited_candidates': len(candidates) - len(batch)})
    result['gaps'].append({'reason': 'active_index_unlisted_contests_unqualified', 'url': archive.url})


def _mg_candidate_batch(candidates, day):
    if len(candidates) <= MAX_CANDIDATES:
        return candidates
    recent = sum(bool((identity := PUBLIC_NOTICE.fullmatch(normalized(title))) and int(identity[3]) == day.year)
                 for title, _ in candidates)
    prefix = min(MAX_CANDIDATES - 4, max(RECENT_EVERY_DAY, recent))
    tail_size = MAX_CANDIDATES - prefix
    tail = candidates[prefix:]
    cycle = (len(tail) + tail_size - 1) // tail_size
    first = day.toordinal() % cycle * tail_size
    return candidates[:prefix] + tail[first:first + tail_size]


def _status(item):
    if item.get('pagination') or item.get('detail', {}).get('attachment_error') or item.get('detail', {}).get('undated_attachments'):
        return 'closure_check_incomplete'
    titles = [normalized(row['title']) for row in item['attachments']]
    if any(TERMINAL.search(title) and not PARTIAL_RESULT.search(title) for title in titles):
        return 'closure_act_requires_original'
    return 'no_terminal_act_in_observed_history'


def _pbh_opening_source(item, *, roster_version=3):
    identity = _notice_identity(item['title'])
    published = item['detail']['publication_date']
    rows = []
    for row in item['attachments']:
        caption = normalized(row['title'])
        if (TERMINAL.search(caption) or caption.startswith(('retificacao', 'anexo'))
                or not any(DOM_ACT.fullmatch(url) for url in row['attachment_urls'])):
            continue
        numbered = _notice_identity(row['title']) == identity
        if row['date'] == published and (numbered or roster_version >= 3 and caption == 'edital'):
            rows.append(row)
        elif roster_version >= 3 and numbered and EDITAL.fullmatch(caption) and row['date'] > published:
            rows.append(row)
    if not identity or len(rows) != 1:
        raise SourceFailure('active_pbh_opening_row_unverified')
    urls = rows[0]['attachment_urls']
    articles = [url for url in urls if DOM_ACT.fullmatch(url)]
    attachments = [url for url in urls if PORTAL_PDF.fullmatch(url)]
    if len(articles) != 1 or len(attachments) != 1 or len(urls) != 2:
        raise SourceFailure('active_pbh_official_opening_links_unverified')
    return identity, published, articles[0], attachments[0]


def _pbh_pdf_scope(pages, identity, institution, published):
    if not 1 <= len(pages) <= 200:
        raise SourceFailure('active_pbh_opening_pdf_unverified')
    opening = normalized(pages[0][:2400])
    issuer = normalized(institution)
    heading, _, clause = opening.partition(' concurso publico para ')
    if (_notice_identity(heading) != identity or issuer not in heading or issuer not in clause
            or not re.search(r'\btornam? public[oa] (?:e estabelecem normas )?(?:para )?(?:a )?realizacao de concurso publico\b',
                             clause)):
        raise SourceFailure('active_pbh_opening_pdf_declaration_unverified')
    for page, text in enumerate(pages, 1):
        ending = re.search(r'pagina (\d+) de (\d+)\s*$', normalized(text))
        if ending is None or (int(ending[1]), int(ending[2])) != (page, len(pages)):
            raise SourceFailure('active_pbh_opening_pdf_page_unverified')
    ending = normalized(pages[-1][-900:])
    signed = re.search(r'belo horizonte, (\d{1,2} de [a-z]+ de 20\d\d)\.', ending)
    if signed is None or dates(signed[1]) != {published} or issuer not in ending:
        raise SourceFailure('active_pbh_opening_pdf_signature_unverified')


def _pbh_dom(fetch, article, item, published, identity, *, allow_plain=False, allow_joint=False):
    candidate = {'date': published, 'publication_id': article.rsplit('/', 1)[-1], 'gazette_url': article}

    def linked_publisher(url, *, parent=None, **kwargs):
        if url == daily_bh_gazette.PUBLISHER and parent is None:
            parent = item['url']
        return fetch(url, parent=parent, **kwargs)

    matched, envelope, _ = daily_bh_gazette._find(linked_publisher, candidate)
    act = envelope.get('data') if isinstance(envelope, dict) and envelope.get('success') is True else None
    agency = act.get('orgao') if isinstance(act, dict) else None
    from rebuild.listings.range_pbh_joint import joint_heading
    joint = joint_heading(matched['title']) if allow_joint else None
    notice = joint[1] if joint else _notice_identity(matched['title'], allow_plain=allow_plain)
    if (notice != identity or not isinstance(agency, dict)
            or agency.get('nome_orgao') != matched['issuer'] or agency.get('poder') != 'E'
            or type(agency.get('id')) is not int or agency['id'] <= 0 or act.get('orgao_id') != agency['id']
            or act.get('id') != int(matched['publication_id']) or act.get('edicao_id') != matched['edition_id']
            or act.get('titulo_ato') != matched['title']):
        raise SourceFailure('active_pbh_official_gazette_identity_unverified')
    return dict(matched, joint=joint, issuer_id=agency['id'], issuer_abbreviation=agency.get('sigla_orgao'),
                publisher_html=act.get('conteudo_html'))


def _material_status(status):
    """Keep a repeat capture of unchanged status equivalent despite unrelated roster changes."""
    return {'kind': status['kind'], 'status': status['status'], 'registration': status['registration'],
            'source_id': status['source_id'], 'source_urls': [row['url'] for row in status['receipts']]}


def _status_date(status, receipts):
    zone = ZoneInfo('America/Sao_Paulo')
    dates_seen = set()
    for source in status['receipts']:
        matched = [row['retrieved_at'] for row in receipts if row['url'] == source['url']
                   and row['sha256'] == source['sha256'] and row['method'] == 'GET' and row['status'] == 200]
        if not matched:
            raise SourceFailure('active_pbh_status_time_unverified')
        for value in matched:
            stamp = datetime.fromisoformat(value)
            if stamp.utcoffset() is None:
                raise SourceFailure('active_pbh_status_time_unverified')
            dates_seen.add(stamp.astimezone(zone).date().isoformat())
    if len(dates_seen) != 1:
        raise SourceFailure('active_pbh_status_time_unverified')
    return dates_seen.pop()


def _record_availability(result, fetch, anchor, url, document, state, reason, *, expected_day=None):
    source = {'url': url, 'document_digest': document}
    day = _status_date({'receipts': [{'url': url, 'sha256': document}]}, fetch.receipts)
    if expected_day is not None and day != expected_day:
        raise SourceFailure('active_pbh_availability_day_conflict')
    result['official_act_availability'].append(availability(anchor, day, source, state, reason))


def _observe_pbh_availability(result, item, fetch, deadline, anchors, roster_version, municipality=None):
    anchor = anchors.get(item['url'])
    if item['closure_check'] == 'closure_act_requires_original':
        if anchor and _notice_identity(item['title']) == anchor['identity']['identifier']:
            same_opening = item['detail']['publication_date'] == anchor['identity']['signed_on']
            if not same_opening and roster_version >= 3:
                try:
                    _, _, article, pdf = _pbh_opening_source(item, roster_version=roster_version)
                except SourceFailure:
                    pass
                else:
                    source = anchor['source_identity']
                    same_opening = (article, pdf) == (source['official_gazette_url'], source['url'])
            if same_opening:
                _record_availability(result, fetch, anchor, item['url'], item['detail']['sha256'], 'withheld',
                                     'official_portal_terminal_caption_conflict')
        return
    if item['closure_check'] != 'no_terminal_act_in_observed_history':
        return
    act, observation = _prove_pbh(item, fetch, deadline, roster_version=roster_version, municipality=municipality)
    pending = {'root_url': HOME, 'official_acts': [act], 'active_candidates': [item],
               'pbh_roster_version': roster_version}
    current, = pbh_anchors(pending)
    if anchor is not None and anchor != current:
        raise SourceFailure('active_pbh_prior_anchor_conflict')
    listing, = [row for row in result['archive_coverage'] if row['url'] == item['listing_url']]
    _record_availability(result, fetch, current, listing['url'], listing['sha256'], 'ongoing',
                         'official_portal_active_membership', expected_day=observation['observed_on'])
    result['official_acts'].append(act)
    result['official_act_observations'].append(observation)


def _prove_pbh(item, fetch, deadline, *, roster_version=3, municipality=None):
    identity, published, article, pdf_url = _pbh_opening_source(item, roster_version=roster_version)
    published_act = _pbh_dom(fetch, article, item, published, identity, allow_plain=roster_version >= 3,
                             allow_joint=roster_version >= 6)
    issuer = published_act['issuer']
    response = fetch(pdf_url, parent=item['url'], limit=8 * MIB)
    if response.url != pdf_url or response.headers.get('content-type', '').partition(';')[0] != 'application/pdf':
        raise SourceFailure('active_pbh_opening_pdf_response_unverified')
    pages = _pdf_text(response.raw, deadline)
    if published_act['joint']:
        from rebuild.listings.range_pbh_joint import corroborate_joint, joint_reference
        original = (published_act, pages, response.raw, article, pdf_url, published)
        if roster_version < 7:
            item['joint_opening'] = corroborate_joint(*original)
            raise SourceFailure('active_pbh_joint_current_status_and_beneficiaries_unverified')
        proof = joint_reference(*original, municipality)
        item['joint_opening'] = {**proof, 'source_checked_at': _joint_check(fetch, proof)}
        raise SourceFailure('active_pbh_joint_current_status_unverified')
    title_issuer = normalized(item['title']).partition('-edital')[0].strip()
    signed_on = published
    roles = {}
    if roster_version >= 3 and article in pages[0]:
        from rebuild.listings.range_pbh_self_run import signed_municipal_opening, status_from_detail

        signed_on = signed_municipal_opening(pages, identity, published, published_act, article, title_issuer)
        status = status_from_detail(item, pages, published_act['publication_id'], fetch.receipts)
        if roster_version >= 5:
            from rebuild.listings.range_pbh_roles import offered_roles

            roles = offered_roles(fetch, item, pages, published_act['publisher_html'], deadline)
    else:
        if normalized(issuer) != title_issuer:
            raise SourceFailure('active_pbh_issuer_unverified')
        _pbh_pdf_scope(pages, identity, issuer, published)
        status = official_status(fetch, pdf_url, pages, issuer, identity)
    if status is None:
        raise SourceFailure('active_pbh_ongoing_status_unqualified')
    document = digest(response.raw)
    text = retain(fetch.directory, '\f'.join(pages).encode())
    owned = [identity, published, article, item['listing_url'], item['detail']['sha256'], document, text, status]
    if roles:
        owned.append(roles)
    proof = digest(canonical(owned))
    institution = 'institution:' + digest(canonical(['pbh-dom-issuer', published_act['issuer_id']]))
    act = {'identity': {'issuer_id': institution, 'kind': 'edital', 'identifier': identity, 'signed_on': signed_on},
           'references': [], 'beneficiary': {'institution_id': institution, 'name': issuer, 'level': 'municipal',
               'power': 'executive', 'jurisdiction_uf': '31', 'jurisdiction_city': '3106200'},
           'lifecycle': 'edital_published', 'published_on': published,
           'source': {'url': pdf_url, 'document_digest': document, 'proof_id': proof},
           'facts': {'it_status': 'unresolved', 'official_gazette_url': article,
                     'current_status': _material_status(status), 'closure_check': item['closure_check'], **roles}}
    validate_evidence(act)
    observation = {'proof_id': proof, 'observed_on': _status_date(status, fetch.receipts),
                   'status_receipts': status['receipts']}
    return act, observation


def _joint_check(fetch, proof):
    stamps = [datetime.fromisoformat(receipt['retrieved_at']) for receipt in fetch.receipts
              if receipt['url'] == proof['pdf_url'] and receipt['sha256'] == proof['pdf_digest']
              and receipt['method'] == 'GET' and receipt['status'] == 200]
    if len(stamps) != 1 or stamps[0].utcoffset() is None:
        raise SourceFailure('active_pbh_joint_receipt_unverified')
    return stamps[0].astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def scan_active_index(root, window, fetch, profile, deadline, *, anchors=(), pbh_roster_version=7):
    """Read active-first candidate and closure indexes while preserving authority coverage gaps."""
    result = {'editions': [], 'publications': [], 'gaps': [], 'archive_coverage': [], 'active_candidates': [],
              'official_acts': [], 'official_act_observations': [], 'official_act_availability': [],
              'active_index_prior_anchors': list(anchors)}
    reader = profile['active_index_family']
    if reader == 'pbh':
        if type(pbh_roster_version) is not int or pbh_roster_version not in (1, 2, 3, 4, 5, 6, 7):
            raise SourceFailure('active_pbh_roster_version_unqualified')
        result['pbh_roster_version'] = pbh_roster_version
        indexed = index_anchors(anchors)
        items = _pbh_inventory(root, fetch, result, window, indexed, pbh_roster_version)
    elif reader == 'mg':
        items = _mg_inventory(root, fetch, profile, result, window)
    else:
        raise SourceFailure('active_index_family_unqualified')
    try:
        for item in items:
            item['closure_check'] = _status(item)
            result['active_candidates'].append(item)
            if reader == 'pbh':
                try:
                    _observe_pbh_availability(result, item, fetch, deadline, indexed, pbh_roster_version,
                                              municipality=profile.get('municipality'))
                except (ValueError, OSError) as error:
                    result['gaps'].append({'reason': str(error)[:240], 'url': item['url'], 'kind': 'opening_pdf'})
    except (ValueError, OSError) as error:
        result['gaps'].append({'reason': str(error)[:240], 'url': root})
    if reader == 'pbh' and pbh_roster_version >= 7:
        result['official_joint_openings'] = [item['joint_opening'] for item in result['active_candidates']
                                             if 'joint_opening' in item]
    result['gaps'].append({'reason': 'active_index_other_authorities_and_powers_unqualified', 'url': root})
    return result


def _replay(result, directory, profiles_path):
    profiles = json.loads(profiles_path.read_bytes())['profiles']
    profile = profiles.get(result['root']['id'])
    if (profile is None or profile.get('protocol') != 'institution-active-index'
            or profile.get('active_index_family') != 'pbh' or result['root_url'] != HOME):
        raise SourceFailure('active_index_replay_source_unqualified')
    window = tuple(date.fromisoformat(day) for day in result['window'])
    with tempfile.TemporaryDirectory(prefix='dentro-active-replay-') as generated:
        fetch = _RetainedCourtFetch(result['requests'], directory.resolve(), Path(generated), profile['hosts'])
        replay = scan_active_index(HOME, window, fetch, profile, time.monotonic() + 120,
                                   anchors=result.get('active_index_prior_anchors', ()),
                                   pbh_roster_version=result.get('pbh_roster_version', 1))
    for key in ('official_acts', 'official_act_observations', 'active_candidates', 'archive_coverage'):
        if result[key] != replay[key]:
            raise SourceFailure('active_index_replay_observation_mismatch')
    return replay


def verify_active_index_evidence(result, directory, *, profiles_path=Path(__file__).with_name('range_sources.json')):
    """Replay an institution index and its official acts from retained exact HTTP evidence."""
    return _replay(result, directory, profiles_path)['official_acts']


def verify_active_availability(result, directory, *, profiles_path=Path(__file__).with_name('range_sources.json')):
    """Replay new dated availability observations independently of the procedural stage."""
    if 'official_act_availability' not in result:
        return []
    observations = _replay(result, directory, profiles_path)['official_act_availability']
    if observations != result['official_act_availability']:
        raise SourceFailure('active_index_availability_replay_mismatch')
    return observations


def verify_joint_openings(result, directory, *, profiles_path=Path(__file__).with_name('range_sources.json')):
    """Replay jointly issued original openings from the qualified public acquisition chain."""
    references = _replay(result, directory, profiles_path).get('official_joint_openings')
    if references is None or references != result.get('official_joint_openings'):
        raise SourceFailure('active_pbh_joint_replay_mismatch')
    return references
