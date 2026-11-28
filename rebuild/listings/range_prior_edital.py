"""Discover comparable prior editais through first-party federal directory members."""

from functools import lru_cache
from pathlib import Path
import re
import time
from urllib.parse import urljoin, urlsplit

from rebuild.core.text import dates, normalized
from rebuild.core.urls import canonical_url
from rebuild.catalog.edition_full_allocation import _UF_CODES, career_label
from rebuild.catalog.edition_opening_policy import _agency_key
from rebuild.catalog.role_matching import Preference, ReviewedFact, it_vocabulary, match_offering
from rebuild.events.historical_it_evidence import validate_history_it
from rebuild.institutions.source import decode
from rebuild.core.encoding import canonical, digest
from rebuild.listings.range_archive import read_archive_html
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_court_dspace import _RetainedCourtFetch, _text
from rebuild.listings.range_http import MIB, SourceFailure
from rebuild.listings.range_registry import verified_members


PROTOCOL = 'federal-roster-prior-edital-v1'
_ROSTER = 'https://www.gov.br/pt-br/orgaos-do-governo'
_HOST = 'www.gov.br'
_DIRECTORY = {'container': 'div#parent-fieldname-text', 'member_row': 'h3', 'members': 'a',
              'url_pattern': r'https?://[^ ]+'}
_ARCHIVE = frozenset({'concursos', 'concursos publicos'})
_EVENT = re.compile(r'concurso(?: publico)?(?: de [a-z -]{3,65})?\s*[-–—:]?\s*(20\d\d)$')
_OPENING = re.compile(r'^edital(?: de abertura|\s+n[.º°o])(?:\b|\s)', re.I)
_NOT_OPENING = re.compile(r'\b(?:retifica\w*|resultado|homolog\w*|suspens\w*|reabert\w*|prorrog\w*)\b')
_CAPTION = re.compile(r'^\s*(?:\d+(?:\.\d+)*\s+)?CARGO(?:\s+[0-9]{1,4})?\s*:\s*([^:]{2,135}?)'
                      r'(?:\s+[-–—]\s+(?:ESPECIALIDADE|ÁREA):\s*([^:]{1,80}))?\s*$', re.I)
_WORKPLACE = re.compile(r'^lotacao\s*:\s*[^:]{2,80}\s+[-–—]\s+([a-z]{2})$')


def _get(fetch, url, parent, limit, deadline):
    if time.monotonic() >= deadline:
        raise SourceFailure('historical_prior_lookup_budget_exhausted')
    response = fetch(url, parent=parent, limit=limit)
    if response.url != url or response.status != 200 or not 0 < len(response.raw) <= limit:
        raise SourceFailure('historical_prior_source_not_direct')
    return response


def _member(roster, employer):
    links = set()
    for record in verified_members(roster, _DIRECTORY):
        if _agency_key(record['name']) != employer:
            continue
        parts = urlsplit(record['url'])
        path = parts.path.rstrip('/')
        if parts.hostname == _HOST and re.fullmatch(r'/[a-z][a-z0-9-]{1,63}/pt-br', path):
            links.add(parts._replace(scheme='https', path=path, netloc=_HOST).geturl())
    if len(links) != 1:
        raise SourceFailure('historical_prior_member_ambiguous_or_unsupported')
    return links.pop()


def _links(response, scope):
    for node in read_archive_html(response).links:
        href = node['attrs'].get('href')
        if not href or len(href) > 2048:
            continue
        parsed = urlsplit(urljoin(response.url, href))
        if (parsed.netloc == _HOST and parsed.scheme in ('http', 'https')
                and parsed.path.startswith(scope + '/') and not parsed.query and not parsed.fragment):
            yield normalized(_text(node)), canonical_url(parsed._replace(scheme='https').geturl())


def _archive_event(fetch, member, latest, deadline):
    scope = urlsplit(member).path
    home = _get(fetch, member, _ROSTER, 3 * MIB, deadline)
    archives = {url for caption, url in _links(home, scope) if caption in _ARCHIVE}
    if len(archives) != 1:
        raise SourceFailure('historical_prior_archive_unqualified')
    archive = _get(fetch, archives.pop(), member, 3 * MIB, deadline)
    events = [(int(match[1]), url) for caption, url in _links(archive, scope)
              if (match := _EVENT.fullmatch(caption)) and int(match[1]) < latest]
    if not events:
        raise SourceFailure('historical_prior_event_unlisted')
    year = max(item[0] for item in events)
    annual = {url for observed, url in events if observed == year}
    if len(annual) != 1:
        raise SourceFailure('historical_prior_event_ambiguous')
    event = _get(fetch, annual.pop(), archive.url, 3 * MIB, deadline)
    originals = {url for caption, url in _links(event, scope)
                 if _OPENING.match(caption) and not _NOT_OPENING.search(caption)
                 and urlsplit(url).path.endswith('.pdf')}
    if len(originals) != 1:
        raise SourceFailure('historical_prior_opening_unqualified')
    return year, event.url, originals.pop(), [digest(page.raw) for page in (home, archive, event)]


@lru_cache(maxsize=1)
def _vocabulary():
    path = Path(__file__).resolve().parents[2]/'backend/reference_data/it_research.json'
    raw = path.read_bytes()
    return it_vocabulary(decode(raw)), digest(raw)


def _confirmed_it(title, specialty, vocabulary):
    # A composite specialty must consist entirely of recognized IT labels.
    parts = re.split(r'\s+[-–—]\s+', specialty) if specialty else [None]
    for part in parts:
        facts = [ReviewedFact('role', 'prior-edital', 'title', title)]
        if part is not None:
            facts.append(ReviewedFact('role', 'prior-edital', 'specialty', part))
        if match_offering('role', tuple(facts), Preference(('ti',), ()), vocabulary).it_status != 'confirmed':
            return False
    return True


def _prior_roles(pages, year, employer, roles, target_workplace, vocabulary):
    if not pages:
        raise SourceFailure('historical_prior_text_unavailable')
    front = [line.strip() for line in pages[0].splitlines()[:24] if line.strip()]
    headings = [i for i, line in enumerate(front) if normalized(line).startswith('edital ')]
    if len(headings) != 1:
        raise SourceFailure('historical_prior_heading_unqualified')
    heading = headings[0]
    dates_found = dates(front[heading])
    if (len(dates_found) != 1 or not next(iter(dates_found)).startswith(f'{year}-')
            or _NOT_OPENING.search(normalized(front[heading]))
            or employer not in {_agency_key(line) for line in front[:heading]}
            or 'concurso publico' not in normalized(' '.join(front[heading:heading + 6]))):
        raise SourceFailure('historical_prior_publisher_or_date_unqualified')
    text = '\n'.join(pages[:10])
    sections = re.findall(r'^\s*[0-9]+\s+DOS CARGOS\s*$(.*?)(?=^\s*[0-9]+\s+[A-ZÁÉÍÓÚÃÕÇ][A-ZÁÉÍÓÚÃÕÇ ]+\s*$)',
                          text, re.M | re.S)
    if len(sections) != 1:
        raise SourceFailure('historical_prior_role_section_unqualified')
    lines = sections[0].splitlines()
    result = set()
    for index, line in enumerate(lines):
        match = _CAPTION.fullmatch(line)
        if (match is None or career_label(match[1]) not in roles
                or not _confirmed_it(match[1].strip(), match[2], vocabulary)):
            continue
        next_line = next((normalized(item) for item in lines[index+1:index+4] if item.strip()), '')
        location = _WORKPLACE.fullmatch(next_line)
        if target_workplace and (location is None or _UF_CODES.get(location[1]) not in target_workplace):
            continue
        title = match[1].strip()
        result.add(f'{title} — {match[2].strip()}' if match[2] else title)
    return sorted(result)


def classify_prior_history(fetch, authorization, roles, deadline):
    """Find precedents for one authorized official employer without an institution-specific seed."""
    employer = _agency_key(authorization['beneficiary']['name'])
    careers = {career_label(role) for role in roles if len(career_label(role).split()) >= 2}
    if not employer or authorization['lifecycle'] != 'authorized' or not careers:
        return []
    roster = _get(fetch, _ROSTER, authorization['source']['url'], 3 * MIB, deadline)
    member = _member(roster, employer)
    year, parent, url, trace = _archive_event(fetch, member, int(authorization['published_on'][:4]), deadline)
    original = _get(fetch, url, parent, 5 * MIB, deadline)
    if original.headers.get('content-type', '').split(';')[0] != 'application/pdf':
        raise SourceFailure('historical_prior_original_media_unqualified')
    vocabulary, vocabulary_digest = _vocabulary()
    roles = _prior_roles(_pdf_text(original.raw, deadline), year, employer, careers,
                         authorization['facts'].get('workplace_ufs'), vocabulary)
    document = digest(original.raw)
    return validate_history_it([{'role_title': title, 'exam_year': year, 'source_url': url,
                                 'document_digest': document, 'proof_id': digest(canonical([
                                     PROTOCOL, authorization['source']['document_digest'], digest(roster.raw), *trace,
                                     year, url, document, title, vocabulary_digest,
                                 ]))} for title in roles])


def replay_prior_history(requests, bodies, authorization, roles, deadline):
    """Repeat directory, navigation, PDF and role checks on the exact retained source chain."""
    fetch = _RetainedCourtFetch(requests, bodies, bodies, (_HOST,))
    return classify_prior_history(fetch, authorization, roles, deadline)
