"""Discover and replay a ministry-linked collective concurso opening and scoped results."""
from datetime import date, timedelta
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time
from urllib.parse import urljoin, urlsplit

from rebuild.blind.handoff_html import dates, normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.catalog.edition_authorization_link import collective_authorizations
from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.events.homologation_scope import homologation_scope
from rebuild.institutions.directory_html import identity
from rebuild.institutions.source import canonical, digest
from rebuild.listings.range_archive import read_archive_html
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_court_dspace import _RetainedCourtFetch
from rebuild.listings.range_http import MIB, SourceFailure

_SCOPED = ('resultado definitivo da classificacao final apos a realizacao da fase', 'homologacao parcial')
_PROGRESS = {
    'recomposicao de vagas remanescentes': 'torna publica a classificacao de pessoas candidatas em razao da '
                                          'necessidade de recomposicao das vagas remanescentes',
    'atualizacao da divulgacao sub judice': 'torna publica a atualizacao da relacao de pessoas candidatas '
                                           'na condicao de sub judice',
}
_LONG_DATE = r'\d{1,2} de [a-z]+ de 20\d{2}'


def _event(root, page, host):
    candidates = set()
    for link in page.links:
        href = urljoin(root, link['attrs']['href'])
        parts = urlsplit(href)
        if parts.scheme == 'https' and parts.hostname == host and not parts.query:
            candidates.add(canonical_url(href))
    if len(candidates) != 1:
        raise SourceFailure('collective_event_route_unverified')
    return candidates.pop()


def _documents(page, event, earliest, through):
    opening, results = set(), set()
    for row in page.rows(event):
        label = normalized(row['caption'])
        is_opening = 'edital de abertura' in label
        if row['chrome'] or not (is_opening or label.startswith(_SCOPED)):
            continue
        url = canonical_url(row['href'], event)
        if urlsplit(url).hostname != urlsplit(event).hostname or not urlsplit(url).path.endswith('.pdf'):
            continue
        if row['date_origin'] != 'component_publication_time' or not row['date']:
            raise SourceFailure('collective_document_date_unverified')
        day = date.fromisoformat(row['date'])
        if day <= through and (is_opening or day >= earliest):
            (opening if is_opening else results).add((day,url))
    if len(opening) != 1 or len(results) > 8:
        raise SourceFailure('collective_dossier_document_scope_unverified')
    return opening.pop(), sorted(results)


def _issuer_heading(issuer_label):
    return r'edital\s+' + re.escape(issuer_label) + r'\s*n[º°o.]?\s*'


def _heading(text, issuer_label):
    prefix = _issuer_heading(issuer_label)
    headings = [line for line in text.splitlines() if re.match(prefix, normalized(line))]
    if len(headings) != 1:
        raise SourceFailure('collective_printed_heading_unverified')
    line = normalized(headings[0])
    number = re.match(prefix + r'(\d{1,8})\b', line)
    stamps = dates(line)
    if number is None or len(stamps) != 1:
        raise SourceFailure('collective_printed_identity_unverified')
    return number[1], stamps.pop(), prefix


def _first_page(fetch, event, url, deadline):
    file = fetch(url, parent=event, limit=12*MIB)
    if file.status != 200 or file.url != url:
        raise SourceFailure('collective_pdf_route_unverified')
    return _pdf_text(file.raw, deadline)[0], digest(file.raw)


def _act(profile, number, signed, day, url, content, facts, lifecycle, references):
    issuer = identity('siorg', profile['institution_siorg'])
    value = {'identity': {'issuer_id':issuer, 'kind':'edital', 'identifier':number, 'signed_on':signed},
             'beneficiary': {'institution_id':issuer,'name':profile['institution_name'],'level':'federal',
                             'power':'executive','jurisdiction_uf':None,'jurisdiction_city':None},
             'published_on':day.isoformat(), 'lifecycle':lifecycle, 'references':references, 'facts':facts,
             'source': {'url':url,'document_digest':content,'proof_id':digest(canonical([url,content,facts]))}}
    validate_evidence(value)
    return value


def _opening(fetch, event, document, profile, deadline):
    day, url = document
    text, content = _first_page(fetch,event,url,deadline)
    number,signed,_ = _heading(text,profile['issuer_label'])
    citations = collective_authorizations(text)
    if citations is None:
        raise SourceFailure('collective_opening_citations_unverified')
    refs, _ = citations
    return _act(profile,number,signed,day,url,content,{'collective_authorizations':refs},'edital_published',[])


def _result(fetch, event, document, profile, deadline, opening):
    day,url = document
    text, content = _first_page(fetch,event,url,deadline)
    number,signed,prefix = _heading(text,profile['issuer_label'])
    owned = re.split(r'(?m)^\s*1\.\s+', text, maxsplit=1)[0]
    source = opening['identity']
    expected = re.escape(source['identifier']) + '/' + source['signed_on'][:4]
    if (date.fromisoformat(signed) <= date.fromisoformat(source['signed_on'])
            or not re.search(r'\b' + prefix + expected + r'\b', normalized(owned))
            or homologation_scope(owned) != 'partial'):
        raise SourceFailure('collective_scoped_result_unverified')
    return _act(profile,number,signed,day,url,content,{'official_clause':normalized(owned)},None,[source])


def _progress_documents(listing, event, window, profile):
    pattern = re.compile(_issuer_heading(profile['issuer_label'])
                         + rf'([1-9]\d{{0,7}}), de ({_LONG_DATE}): (.+)')
    documents = {}
    for row in listing.rows(event):
        match = pattern.fullmatch(normalized(row['caption']))
        if row['chrome'] or match is None or match[3] not in _PROGRESS:
            continue
        if row['date_origin'] != 'component_publication_time' or not row['date']:
            raise SourceFailure('collective_progress_listing_date_unverified')
        day = date.fromisoformat(row['date'])
        if not window[0] <= day <= window[1]:
            continue
        url = canonical_url(row['href'], event)
        parts = urlsplit(url)
        if parts.hostname != urlsplit(event).hostname or parts.query or not parts.path.endswith('.pdf'):
            raise SourceFailure('collective_progress_pdf_route_unverified')
        signed, = dates(match[2])
        key = match[1], signed
        document = day, url, *key, match[3]
        if key in documents and documents[key] != document:
            raise SourceFailure('collective_progress_listing_identity_conflict')
        documents[key] = document
    if len(documents) > 8:
        raise SourceFailure('collective_progress_document_scope_unverified')
    return sorted(documents.values())


def _progress(fetch, event, document, profile, deadline, opening):
    day, url, expected_number, expected_signed, stage = document
    text, content = _first_page(fetch, event, url, deadline)
    number, signed, prefix = _heading(text, profile['issuer_label'])
    source = opening['identity']
    first = normalized(text)
    stamp = re.search(r'diario oficial da uniao publicado em:\s*(\d{2}/\d{2}/\d{4})\s*\|'
                      r'\s*edicao: \d+\s*\|\s*secao: 3\s*\|\s*pagina: \d+', first)
    # The browser print header repeats the title before the official masthead.
    heading = re.compile(rf'{prefix}{re.escape(number)}, de {_LONG_DATE}').search(first, stamp.end()) if stamp else None
    if ((number, signed) != (expected_number, expected_signed)
            or not source['signed_on'] < signed <= day.isoformat() or day.isoformat() < opening['published_on']
            or stamp is None or dates(stamp[1]) != {day.isoformat()} or heading is None
            or normalized(profile['institution_name']) not in first[stamp.end():heading.start()]):
        raise SourceFailure('collective_progress_printed_identity_unverified')
    # Only the operative introduction binds the parent. Annex references can cite unrelated acts.
    introduction = re.split(r'(?m)^\s*1[.]\s+', text, maxsplit=1)[0]
    authority, operation, _ = normalized(introduction)[heading.end():].partition(_PROGRESS[stage])
    citation = re.compile(rf'\b{prefix}([1-9]\d{{0,7}})(?:/(20\d{{2}}))?(?![\d/])'
                          rf'(?:\s*[-–]\s*[^,.;]{{1,100}})?,\s*de ({_LONG_DATE})')
    refs = citation.findall(authority)
    if (not operation or not refs or len(refs) != len(re.findall(r'\b' + prefix, authority))
            or any(ref != source['identifier'] or year not in ('', source['signed_on'][:4])
                   or dates(signed_on) != {source['signed_on']} for ref, year, signed_on in refs)):
        raise SourceFailure('collective_progress_opening_or_clause_unverified')
    return _act(profile, number, signed, day, url, content, {'official_progress': stage}, None, [source])


def _read_progress(listing, event, window, fetch, profile, deadline, acts, gaps):
    try:
        documents = _progress_documents(listing, event, window, profile)
    except (ValueError, OSError) as error:
        gaps.append({'url': event, 'reason': str(error)[:240], 'stage': 'collective_progress'})
        return
    known = {act['identity']['identifier'] for act in acts}
    for document in documents:
        try:
            act = _progress(fetch, event, document, profile, deadline, acts[0])
            number = act['identity']['identifier']
            if number in known:
                raise SourceFailure('collective_progress_identity_conflict')
        except (ValueError, OSError) as error:
            gaps.append({'url': document[1], 'reason': str(error)[:240], 'stage': 'collective_progress'})
            continue
        acts.append(act)
        known.add(number)


def scan(root, window, fetch, profile, deadline):
    """Read a bounded dossier from its reviewed ministry root and retain exact publisher originals."""
    ministry = fetch(root)
    event = _event(root, read_archive_html(ministry), profile['organizer_host'])
    page = fetch(event,parent=root)
    through = window[1]
    listing = read_archive_html(page)
    # An older partial result still contributes role coverage while the dossier is active.
    earliest = date.min if profile.get('role_homologation') else through-timedelta(days=365)
    opening, results = _documents(listing,event,earliest,through)
    acts = [_opening(fetch,event,opening,profile,deadline)]
    gaps = []
    authority_root = profile.get('authority_root')
    if authority_root:
        from rebuild.listings.collective_authority import resolve

        try:
            found, gaps = resolve(fetch,authority_root,root,acts[0])
            if found:
                acts[0]['facts']['collective_authorization_evidence'] = found
        except (ValueError,OSError) as error:
            gaps.append({'reason':str(error)[:240], 'url':authority_root})
    for doc in results:
        try:
            acts.append(_result(fetch,event,doc,profile,deadline,acts[0]))
        except (ValueError,OSError) as error:
            gaps.append({'reason':str(error)[:240], 'url':doc[1]})
    audit = None
    if profile.get('role_homologation'):
        from rebuild.listings.collective_role_sources import read_roles
        try:
            audit = read_roles(listing,event,through,fetch,deadline,opening[1],
                               [act['source']['url'] for act in acts[1:]])
            rows = [row for group in audit['organs'].values() for row in group]
            acts[0]['facts']['role_homologation'] = {
                'verified':sum(row['homologation'] is not None for row in rows), 'total':len(rows),
                'complete':audit['parent_finalized'], 'gap_count':len(audit['gaps']),
                'report_digest':digest(canonical(audit))}
        except (ValueError,OSError) as error:
            gaps.append({'url':event,'reason':str(error)[:240],'stage':'role_homologation'})
    if profile.get('collective_progress'):
        # Progress is independent of homologation and must leave existing act ordinals intact.
        _read_progress(listing, event, window, fetch, profile, deadline, acts, gaps)
    return {'editions':[],'publications':[],'official_acts':acts,'gaps':gaps,
            'collective_authority_version': int(bool(authority_root)),
            'role_homologation_version': int(bool(profile.get('role_homologation'))),
            'collective_progress_version': int(bool(profile.get('collective_progress'))),
            'role_homologation_report':audit,
            'archive_coverage':[{'url':event,'sha256':digest(page.raw),'scope':'collective opening and scoped results'}]}


def replay(payload, directory, root, profile):
    """Rebuild the acts from retained publisher bytes before allowing catalog publication."""
    if payload['root_url'] != root:
        raise SourceFailure('collective_replay_root_unverified')
    window = tuple(date.fromisoformat(day) for day in payload['window'])
    if not payload.get('collective_authority_version'):
        profile = {key:value for key,value in profile.items() if key != 'authority_root'}
    if not payload.get('role_homologation_version'):
        profile = {key:value for key,value in profile.items() if key != 'role_homologation'}
    if payload.get('collective_progress_version') == 1:
        if not profile.get('collective_progress'):
            raise SourceFailure('collective_progress_replay_profile_unverified')
    else:
        profile = {key:value for key,value in profile.items() if key != 'collective_progress'}
    with TemporaryDirectory(prefix='dentro-collective-') as scratch:
        fetch = _RetainedCourtFetch(payload['requests'],directory.resolve(),Path(scratch),profile['hosts'],
                                    selected_edges_only=True)
        rebuilt = scan(root,window,fetch,profile,time.monotonic()+80)
        fetch.require_unambiguous_reads()
    if (rebuilt['official_acts'] != payload['official_acts']
            or rebuilt['role_homologation_report'] != payload.get('role_homologation_report')):
        raise SourceFailure('collective_replay_acts_differ')
    return rebuilt['official_acts']
