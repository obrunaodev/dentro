"""Walk narrow official referral routes and return evidence for one organizer event."""

import re
from urllib.parse import urlsplit

from rebuild.blind.handoff import notice_urls
from rebuild.core.text import normalized
from rebuild.core.urls import canonical_url
from rebuild.listings import dossier_event_identity as identity
from rebuild.listings import range_ibgp_status as ibgp
from rebuild.listings.dossier_event_directory import directory_referrals, self_run_event
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import SourceFailure
from rebuild.listings.range_trt10_organizer import API, EVENT, EVENT_HOST


CEBRASPE_AUTHORITY = re.compile(
    r'(?:execucao (?:e )?de responsabilidade d[oa]|executado pel[oa]|banca organizadora(?: sera)?[: ]+) '
    r'(?:cebraspe|centro brasileiro de pesquisa)')
IBGP_AUTHORITY = re.compile(
    r'(?:(?:organizad[oa]|conduzid[oa]) pel[oa]|execucao (?:sera )?(?:d[oa]|sob a responsabilidade d[oa])|'
    r'banca organizadora:?) (?:ibgp|instituto brasileiro de gestao e pesquisa)')
IBGP_HOSTS = {urlsplit(item).hostname for item in (ibgp.HOME, ibgp.CURRENT)}
API_HOST = urlsplit(API).hostname


def _in_scope(url, scope):
    path, base = urlsplit(url), urlsplit(scope)
    return path.hostname == base.hostname and (path.path.rstrip('/') == base.path.rstrip('/')
                                               or path.path.startswith(base.path.rstrip('/') + '/'))


def organizer_route(url):
    """Recognize only the supported exact event pages and qualified public index roots."""
    route = urlsplit(url)
    if route.hostname == EVENT_HOST and not route.query and EVENT.fullmatch(route.path):
        return 'cebraspe'
    if route.hostname in IBGP_HOSTS and (route.path == '/' and not route.query
            or route.hostname == urlsplit(ibgp.CURRENT).hostname and route.path == '/concurso.jsp'
            and re.fullmatch(r'cod=[1-9][0-9]{0,12}', route.query)):
        return 'ibgp'
    return None


def _permitted(url, routes):
    path = urlsplit(url)
    if url in routes or organizer_route(url):
        return True
    if path.hostname == EVENT_HOST:
        return not path.query and bool(re.fullmatch(r'/concursos/static/js/main\.[a-f0-9]{8,32}\.chunk\.js', path.path))
    if path.hostname == API_HOST:
        return not path.query and bool(re.fullmatch(r'/cebraspe/eventos/[A-Za-z0-9_]{1,60}', path.path))
    if path.hostname != urlsplit(ibgp.CURRENT).hostname:
        return False
    if path.path in ('/js/RestCandidato.js', '/js/concurso2.js'):
        return not path.query or bool(re.fullmatch(r'v=[0-9]{1,8}', path.query))
    return not path.query and bool(re.fullmatch(r'/rest/concurso/(?:emAndamento|encerradas|[1-9][0-9]{0,12})', path.path))


class EventFetch(OfficialFetch):
    """Record exact source grants and constrain every redirect to a qualified role."""

    def __init__(self, root, directory, deadline, *, network=None):
        hosts = {urlsplit(root).hostname, EVENT_HOST, API_HOST, *IBGP_HOSTS}
        super().__init__(root, {'hosts': sorted(hosts)}, directory, deadline, network=network)
        self.routes = {self.root}
        self.seen.add(self.root)  # The independently approved original is the initial parent.

    def grant(self, url):
        """Grant an exact official route established by authority or the institution directory."""
        self.routes.add(url)
        self.hosts |= {urlsplit(url).hostname}

    def _authorization(self, url, parent, method, body, headers):
        if not _permitted(url, self.routes):
            raise SourceFailure('event_route_outside_qualified_scope')
        if parent and organizer_route(parent) and organizer_route(url):
            provider = organizer_route(parent)
            if provider != organizer_route(url):
                raise SourceFailure('organizer_redirect_changes_authority')
            if provider == 'cebraspe' and urlsplit(parent).path.rstrip('/').casefold() != urlsplit(url).path.rstrip('/').casefold():
                raise SourceFailure('organizer_redirect_changes_event')
        return super()._authorization(url, parent, method, body, headers)

    def _fetch(self, url, parent, method, body, headers, limit, timeout, **options):
        if self.requests >= 28:
            raise SourceFailure('event_request_budget_exhausted')
        return super()._fetch(url, parent, method, body, headers, limit, timeout, **options)


def _link(url, base, literal, kind, sha256, **extra):
    return {'parent': base, 'parent_sha256': sha256, 'literal': literal,
            'url': canonical_url(url, base), 'kind': kind, **extra}


def _referrals(text, hrefs, base, sha256):
    links = []
    if len(text) > 500000 or len(hrefs) > 500:
        raise SourceFailure('opening_referral_scope_exceeds_budget')
    # The existing printed URL reader accepts at most 100,000 characters per call.
    for start in range(0, len(text), 99000):
        for row in notice_urls(text[start:start + 100000]):
            if not row['error']:
                links.append(_link(row['url'], base, row['text'], 'printed', sha256, offset=start + row['start']))
    for literal in hrefs:
        try:
            links.append(_link(literal, base, literal, 'href', sha256))
        except ValueError:
            continue
    if len(links) > 750:
        raise SourceFailure('opening_referral_scope_exceeds_budget')
    return links


def _delegations(text):
    flat = normalized(text[:100000])
    return {name for name, rules in (('cebraspe', (CEBRASPE_AUTHORITY,)),
                                     ('ibgp', (IBGP_AUTHORITY, ibgp.AUTHORITY)))
            if any(rule.search(flat) for rule in rules)}


def _candidates(referrals, delegation):
    return {(edge['url'], edge['parent']) for edge in referrals if
            (provider := organizer_route(edge['url'])) and (provider in delegation or edge['kind'] == 'institution_href')}


def _visit(fetch, candidates, expected):
    if len(candidates) > 8:
        raise SourceFailure('organizer_event_ambiguous')
    unique = {}
    # An index referral and an event URL can resolve to the same event. Keep both provenance edges.
    fingerprints = set()
    for url, parent in sorted(candidates):
        # Equivalent URL spellings share the provider's stable route identity.
        route = urlsplit(url)
        key = (route.hostname, route.path.rstrip('/').casefold(), route.query)
        if key in fingerprints:
            continue
        fingerprints.add(key)
        reader = identity.cebraspe_event if organizer_route(url) == 'cebraspe' else identity.ibgp_event
        event = reader(fetch, url, parent, expected)
        unique[event['organizer'], event['id']] = event
    if len(unique) != 1:
        raise SourceFailure('organizer_event_ambiguous' if unique else 'organizer_destination_missing')
    return unique.popitem()[1]


def resolve(expected, source, fetch, *, directories=(), appointment=None):
    """Return a generation-ready event proof or an explicit pending reason and receipts."""
    proof = {'opening': expected._asdict(), 'source': source['url'], 'source_sha256': source['sha256'],
             'referrals': [], 'receipts': fetch.receipts}
    if 'scanned_pages' in source:
        proof['scanned_pages'] = source['scanned_pages']
    try:
        links = _referrals(source['text'], source['hrefs'], source['url'], source['sha256'])
        proof['referrals'].extend(links)
        delegates = _delegations(source['text'])
        candidates = _candidates(links, delegates)
        if appointment is not None:
            published = _referrals(appointment['text'], appointment['hrefs'], appointment['url'], appointment['sha256'])
            proof['referrals'].extend(published)
            proof['appointment'] = {key: value for key, value in appointment.items() if key not in ('text', 'hrefs')}
            candidates = _candidates(published, _delegations(appointment['text']))
            if not candidates:
                raise SourceFailure('organizer_appointment_referral_unverified')
        if not candidates:
            entries = [item for item in directories if normalized(item['issuer']) == normalized(expected.issuer)]
            portal = self_run_event(fetch, source, expected, entries)
            if portal is not None:
                return {**proof, 'state': 'resolved', 'event': portal}
            directory_edges = directory_referrals(fetch, source, expected, entries, links)
            proof['referrals'].extend(directory_edges)
            candidates = _candidates(directory_edges, delegates)
        return {**proof, 'state': 'resolved', 'event': _visit(fetch, candidates, expected)}
    except (OSError, ValueError) as error:
        return {**proof, 'state': 'pending', 'issue': str(error)[:240]}
