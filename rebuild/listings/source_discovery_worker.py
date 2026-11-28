"""Resolve missing public routes from reviewed official directory roots."""
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from threading import Lock
from time import monotonic
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.core.text import normalized
from rebuild.core.urls import canonical_url
from rebuild.core.encoding import digest
from rebuild.listings.national_source_leads import INVENTORY, institution_candidates, publisher_candidates
from rebuild.listings.range_http import _one_request
from rebuild.transport.bodies import retain
from rebuild.listings.scope_policy import applicable
from rebuild.listings.source_url_registry import _record


ROOTS = Path(__file__).with_name('source_discovery_roots.json')
_HOST_LOCKS = tuple(Lock() for _ in range(64))


class DirectoryLinks(HTMLParser):
    """Read literal anchor captions while ignoring script and style text."""

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.links, self.text = [], []
        self.anchor, self.hidden = None, False
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag in ('script','style'):
            self.hidden = True
        if tag == 'a':
            urls = {value for key,value in attrs if key == 'href' and value}
            self.anchor = (urls.pop(), []) if len(urls) == 1 else None

    def handle_endtag(self, tag):
        if tag in ('script','style'):
            self.hidden = False
        if tag == 'a' and self.anchor:
            url, text = self.anchor
            self.links.append((normalized(' '.join(text)),url))
            self.anchor = None

    def handle_data(self, data):
        if not self.hidden:
            if len(self.text) < 12000:
                self.text.append(data)
            if self.anchor:
                self.anchor[1].append(data)


def _fetch(url, deadline):
    # Serialize work on a publisher even when two independent scopes are in flight.
    lock = _HOST_LOCKS[hash(_authority(url)) % len(_HOST_LOCKS)]
    if not lock.acquire(timeout=max(0, deadline-monotonic())):
        raise ValueError('publisher_busy_until_deadline')
    try:
        return _one_request(url,'GET',None,{},3*1024*1024,deadline,contexts={}, bounded_gzip=True)
    finally:
        lock.release()


def _authority(url):
    return urlsplit(url).hostname.removeprefix('www.')


def _probe(url, evidence_dir, deadline, fetch, *, include_content_type=False):
    seen = set()
    while url not in seen and len(seen) < 3:
        seen.add(url)
        response = fetch(url,deadline)
        if response.url != url:
            raise ValueError('Publisher response identity changed')
        if response.status in (301,302,303,307,308) and response.headers.get('location'):
            destination = canonical_url(response.headers['location'],url)
            if _authority(destination) != _authority(url):
                raise ValueError('Publisher redirect leaves its verified authority')
            url = destination
            continue
        proof = {'url':url,'status':response.status}
        if response.status == 200 and response.raw:
            proof['sha256'] = retain(evidence_dir,response.raw)
        if include_content_type:
            proof['content_type'] = response.headers.get('content-type')
        return proof
    raise ValueError('Publisher redirect budget exhausted')


def _publisher(targets, evidence_dir, deadline, fetch):
    if not targets or len(targets) > 2:
        raise ValueError('publisher_link_missing_or_ambiguous')
    parts = {(_authority(url),urlsplit(url).path,urlsplit(url).query) for url in targets}
    if len(parts) != 1:
        raise ValueError('publisher_link_missing_or_ambiguous')
    host, _, _ = parts.pop()
    if not host.endswith(('.gov.br','.leg.br')):
        raise ValueError('publisher_destination_outside_government_authority')
    results = []
    for url in sorted(targets):
        try:
            results.append(_probe(url,evidence_dir,deadline,fetch))
        except (OSError, ValueError) as error:
            results.append({'url':url,'error':type(error).__name__})
    if len(results) > 1 and (not results[0].get('sha256')
                            or results[0]['sha256'] != results[1].get('sha256')):
        raise ValueError('publisher_alias_content_unverified')
    url = min(targets,key=lambda target: (urlsplit(target).hostname.startswith('www.'), target))
    return url, results


def _read_root(rule, evidence_dir, deadline, fetch):
    url = canonical_url(rule['url'])
    response = fetch(url,deadline)
    if (response.url != url or response.status != 200
            or 'text/html' not in response.headers.get('content-type','').lower()):
        raise ValueError('Official directory missing or unavailable')
    charset = 'iso-8859-1' if 'iso-8859-1' in response.headers.get('content-type','').lower() else 'utf-8'
    directory = DirectoryLinks(response.raw.decode(charset))
    if not any(normalized(rule['authority_marker']) in normalized(part)
               for part in directory.text if len(part) <= 100000):
        raise ValueError('Official directory authority marker not found')
    proof = {'root':url, 'root_sha256':retain(evidence_dir,response.raw),
             'authority_marker':rule['authority_marker']}
    routes = [('orgao',url,rule['organization_scopes'],proof)] if rule['organization_scopes'] else []
    if 'publisher_caption' not in rule:
        return routes, None
    caption = normalized(rule['publisher_caption'])
    targets = {canonical_url(href,url) for label,href in directory.links if label == caption}
    try:
        target, endpoints = _publisher(targets,evidence_dir,deadline,fetch)
    except (OSError, ValueError) as error:
        return routes, str(error)[:240]
    issue = None if all(endpoint.get('sha256') for endpoint in endpoints) else 'publisher_endpoint_unqualified'
    if issue is None:
        routes.append(('diario', target, rule['scopes'],
                       {**proof, 'citation': rule['publisher_caption'], 'endpoints': endpoints}))
    if archive := rule.get('archive'):
        from rebuild.listings.source_sinj_archive import qualify

        try:
            host = urlsplit(archive['url']).hostname
            if not any(re.search(r'https?://'+re.escape(host)+r'(?:/|$)',part) for part in directory.text):
                raise ValueError('official_archive_referral_missing')
            archive_proof = qualify(archive, evidence_dir, deadline, fetch)
            routes.append(('diario', archive['url'], rule['scopes'],
                           {**proof, 'root': archive['url'], 'directory_url': url,
                            'directory_sha256': proof['root_sha256'],
                            'root_sha256': archive_proof['directory_sha256'], 'archive': archive_proof}))
            issue = None
        except (KeyError, OSError, ValueError) as error:
            issue = str(error)[:240]
    return routes, issue


def _directory_masthead(candidate, final_url, headings):
    from rebuild.inventory.municipal_portals import issuer_in_title
    from rebuild.listings.national_source_leads import municipal_identity, municipal_uf

    scope = candidate.get('scope', '')
    if (not scope.startswith('municipal:') or not candidate.get('directory_url')
            or not re.fullmatch('[a-f0-9]{64}', candidate.get('directory_sha256', ''))
            or candidate.get('portal_type') == 'hosted_transparency'):
        return None
    uf, authority = municipal_uf(scope), municipal_identity(scope)
    portal = urlsplit(final_url)
    if (portal.path not in ('', '/') or portal.query or not uf or not authority
            or not portal.hostname.endswith((f'.{uf.lower()}.gov.br', f'.{uf.lower()}.leg.br'))):
        return None
    if not issuer_in_title(authority, candidate['authority']):
        return None
    for heading in headings:
        explicit_uf = re.search(r'[-/(]\s*([A-Za-z]{2})\s*\)?\s*$', heading)
        if (not explicit_uf or explicit_uf[1].upper() == uf) and issuer_in_title(authority, heading):
            return heading
    return None


def _verified_portal(candidate, bodies, deadline, fetch):
    from rebuild.core.html import ReferralHTML, node_text
    from rebuild.listings.source_portal_html import decode

    class PortalIdentityHTML(ReferralHTML):
        def handle_starttag(self, tag, attrs):
            # Decorative duplicate attributes cannot affect text identity. Conflicting hrefs or
            # description attributes still fail at the underlying HTML parser boundary.
            relevant = {'a': ('href',), 'meta': ('name','content')}.get(tag, ())
            super().handle_starttag(tag, [(key, value) for key, value in attrs if key in relevant])

    proof = _probe(candidate['url'], bodies, deadline, fetch, include_content_type=True)
    if 'sha256' not in proof:
        raise ValueError('inventory_portal_unavailable')
    if parse_qs(urlsplit(proof['url']).query).get('pagina') == ['404']:
        raise ValueError('inventory_portal_not_found')
    if candidate.get('portal_type') == 'hosted_transparency':
        before, after = (urlsplit(candidate['url']), urlsplit(proof['url']))
        if before._replace(path=before.path.rstrip('/')) != after._replace(path=after.path.rstrip('/')):
            raise ValueError('hosted_tenant_redirect_changed')
    text, charset = decode((bodies / proof['sha256']).read_bytes(), proof['content_type'])
    page = PortalIdentityHTML(text)
    marker = normalized(candidate['authority'])
    titles = [normalized(node_text(node)) for node in page.nodes
              if node['tag'] in ('title', 'h1', 'h2') and len(node_text(node)) < 300]
    titles.extend(normalized(node['attrs']['content']) for node in page.nodes
                  if node['tag'] == 'meta' and node['attrs'].get('name') == 'description'
                  and 0 < len(node['attrs'].get('content', '')) < 300)
    from rebuild.inventory.am_institution_referrals import mastheads
    titles.extend(mastheads(page, proof['url']))
    if candidate.get('seed_basis'):
        from rebuild.inventory.municipal_portals import issuer_in_title
        identity_titles = [node_text(node) for node in page.nodes if node['tag'] in ('title','h1')
                           and 0 < len(node_text(node)) <= 300]
        matches = any(issuer_in_title(marker, title) for title in (*identity_titles, *mastheads(page, proof['url'])))
    elif candidate.get('access') in ('source_read', 'directory_reference_only'):
        from rebuild.inventory.authority_directories import issuer_matches, retired_portal
        if retired_portal(titles):
            raise ValueError('official_portal_has_moved')
        matches = any(issuer_matches(candidate, title) for title in titles)
    else:
        matches = any(re.search(r'(?<!\w)' + re.escape(marker) + r'(?!\w)', title) for title in titles)
    if not matches:
        from rebuild.inventory.authority_directories import retired_portal
        # A shortened city-hall name is useful only when the directory, UF and masthead agree.
        headings = [node_text(node) for node in page.nodes if node['tag'] == 'title'
                    and 0 < len(node_text(node)) <= 300]
        heading = _directory_masthead(candidate, proof['url'], headings)
        if not heading or retired_portal(titles):
            raise ValueError('inventory_portal_authority_unverified')
        candidate = {**candidate, 'issuer_masthead': heading}
    return {
        **candidate, 'root': proof['url'], 'root_sha256': proof['sha256'],
        'root_charset': charset, 'root_content_type': proof['content_type'],
        'verification': ('state_domain_and_live_issuer' if candidate.get('seed_basis') in ('community_nomination','indexed_government_url','official_site_capture')
                         else 'official_directory_and_live_portal'),
    }


def _peer_routes(scope, bodies, deadline, fetch, inventory):
    from rebuild.listings.national_source_leads import municipal_identity, municipal_peer, municipal_uf
    from rebuild.listings.municipal_archive_referrals import peer_links

    peer = municipal_peer(scope)
    expected = municipal_identity(scope, inventory) if peer else None
    if not expected:
        return [], []
    issues = []
    for candidate in institution_candidates(peer, inventory)[:2]:
        try:
            directory = _verified_portal(candidate, bodies, deadline, fetch)
            raw = (bodies / directory['root_sha256']).read_bytes()
            for url in peer_links(scope, expected, directory['root'], raw, municipal_uf(scope, inventory)):
                lead = dict(scope=scope, authority=expected, url=url, directory_url=directory['root'],
                            directory_sha256=directory['root_sha256'], seed_basis='sibling_referral')
                try:
                    proof = _verified_portal(lead, bodies, deadline, fetch)
                except (OSError, ValueError) as error:
                    issues.append(str(error)[:240])
                    continue
                proof['referring_scope'] = peer
                return [('orgao', proof['root'], [scope], proof)], issues
        except (OSError, ValueError) as error:
            issues.append(str(error)[:240])
    return [], issues or ['sibling_official_referral_missing']


def _inventory_routes(scope, bodies, deadline, fetch, inventory=INVENTORY):
    candidates = institution_candidates(scope, inventory)
    if not candidates and scope.startswith('municipal:'):
        return _peer_routes(scope, bodies, deadline, fetch, inventory)
    issues = []
    for candidate in candidates:
        try:
            proof = _verified_portal(candidate, bodies, deadline, fetch)
            return [('orgao', proof['root'], [scope], proof)], issues
        except (OSError, ValueError) as error:
            issues.append(str(error)[:240])
    if candidates and scope.startswith('municipal:') and monotonic() < deadline:
        routes, peer_issues = _peer_routes(scope, bodies, deadline, fetch, inventory)
        return routes, issues + peer_issues
    return [], issues or ['official_root_unqualified']


def _inventory_publishers(scope, today, bodies, deadline, fetch, inventory=INVENTORY):
    from rebuild.listings import source_amm_mt, source_ciga, source_dom_es, source_gazette_witness, source_sigpub
    from rebuild.listings import source_directory_edition
    from rebuild.listings.publisher_rules import CIGA_SIGNED_PDF_LIMIT

    def ciga_fetch(url, deadline):
        if re.fullmatch(r'https://s3cache[.]dom[.]sc[.]gov[.]br/edicoes/20[0-9]{2}/'
                        r'(?:0[1-9]|1[0-2])/[0-9]+_edicao_[0-9]+_assinada[.]pdf', url):
            return _one_request(url, 'GET', None, {}, CIGA_SIGNED_PDF_LIMIT, deadline, contexts={})
        return fetch(url, deadline)

    routes, issues = [], []
    readers = {'sigpub': source_sigpub, 'gazette-witness': source_gazette_witness,
               'ciga': source_ciga, 'amm-mt': source_amm_mt, 'dom-es': source_dom_es,
               'official-edition': source_directory_edition}
    for candidate in publisher_candidates(scope, inventory):
        try:
            reader = readers[candidate['provider']]
            request = ciga_fetch if reader is source_ciga and fetch is _fetch else fetch
            url, proof = reader.qualify(candidate, today, bodies, deadline, request)
            routes.append(('diario', url, [scope], proof))
        except (OSError, ValueError) as error:
            issues.append(str(error)[:240])
    return routes, issues


def _claim(connection, token):
    with connection.transaction():
        connection.execute('''INSERT INTO public.dentro_iaia_source_discovery_attempt (scope)
            SELECT q.scope FROM public.dentro_iaia_official_source_discovery q
            WHERE q.state='pending' AND q.kind IN ('orgao','diario') AND NOT EXISTS (
                SELECT 1 FROM public.dentro_iaia_source_discovery_attempt a WHERE a.scope=q.scope)
            GROUP BY q.scope ORDER BY min(q.requested_on), (q.scope LIKE 'municipal:%'), md5(q.scope)
            LIMIT 32 ON CONFLICT DO NOTHING''')
        return connection.execute('''WITH due AS (
            SELECT a.scope FROM public.dentro_iaia_source_discovery_attempt a
            WHERE a.next_attempt<=clock_timestamp() AND EXISTS (
                SELECT 1 FROM public.dentro_iaia_official_source_discovery q WHERE q.scope=a.scope AND q.state='pending' AND q.kind IN ('orgao','diario'))
            ORDER BY a.next_attempt,a.scope FOR UPDATE OF a SKIP LOCKED LIMIT 1
        ) UPDATE public.dentro_iaia_source_discovery_attempt a SET lease=%s,
          attempts=attempts+1,next_attempt=clock_timestamp()+interval '2 minutes'
          FROM due WHERE a.scope=due.scope RETURNING a.scope, a.attempts''',(token,)).fetchone()


def _settle(connection, scope, token, routes, issues):
    with connection.transaction():
        pending = {kind for kind, in connection.execute("""SELECT kind FROM
            public.dentro_iaia_official_source_discovery WHERE scope=%s AND state='pending'""", (scope,))}
        advanced = any(kind in pending and scope in keys for kind, _, keys, _ in routes)
        done = connection.execute('''UPDATE public.dentro_iaia_source_discovery_attempt
            SET lease=NULL,next_attempt=clock_timestamp()+interval '1 day'*
                CASE WHEN %s THEN 1 ELSE least(7, 1 << least(3,greatest(0,attempts-1))) END,receipt=%s
            WHERE scope=%s AND lease=%s AND next_attempt>clock_timestamp()''',
            (advanced,Jsonb({'issues':issues,'urls':sorted({r[1] for r in routes})}),scope,token))
        if not done.rowcount:
            return False
        day, = connection.execute("SELECT (clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date").fetchone()
        for kind,url,scopes,proof in routes:
            if not scopes:
                continue
            key = 'discovery:'+digest(proof['root'].encode())
            _record(connection,scopes,kind,key,day,url,proof)
    return True


def _cached_portal(connection, scope, bodies):
    rows = connection.execute("""SELECT evidence FROM (
        SELECT DISTINCT ON (route_key) evidence,recorded_at FROM public.dentro_iaia_official_source_history
        WHERE scope=%s AND kind='orgao' ORDER BY route_key,observed_on DESC,recorded_at DESC,evidence_sha256 DESC
        ) latest WHERE evidence->>'verification' IN ('official_directory_and_live_portal','state_domain_and_live_issuer')
        AND recorded_at >= clock_timestamp() - interval '1 day' ORDER BY recorded_at DESC LIMIT 4""", (scope,))
    for (proof,) in rows:
        key = proof.get('root_sha256', '')
        if re.fullmatch('[a-f0-9]{64}', key):
            path = bodies / key
            if path.is_file() and path.stat().st_size <= 3*1024*1024 and digest(path.read_bytes()) == key:
                return proof
    return None


def _resolve_demand(connection, scope, wanted, routes, issues, bodies, deadline, fetch, inventory):
    from rebuild.listings.municipal_archive_referrals import qualify, seeds

    def accept(reader, *args):
        try:
            found, gaps = reader(*args)
            routes.extend(found)
            issues.extend(gaps)
        except (OSError, ValueError) as error:
            issues.append(str(error)[:240])

    def found(kind):
        return any(k == kind and scope in keys for k, _, keys, _ in routes)

    needs_publisher = 'diario' in wanted and not found('diario')
    if needs_publisher:
        today, = connection.execute("SELECT (clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date").fetchone()
        accept(_inventory_publishers, scope, today, bodies, deadline, fetch, inventory)
        needs_publisher = not found('diario')
    cached = _cached_portal(connection, scope, bodies) if needs_publisher else None
    if not found('orgao') and ('orgao' in wanted or (needs_publisher and not cached)) and monotonic() < deadline:
        accept(_inventory_routes, scope, bodies, deadline, fetch, inventory)
    if needs_publisher and monotonic() < deadline:
        portal = next((proof for kind, _, keys, proof in routes if kind == 'orgao' and scope in keys and
                       proof.get('verification') in ('official_directory_and_live_portal','state_domain_and_live_issuer')), cached)
        if portal:
            accept(qualify, scope, portal, today, bodies, deadline, fetch, seeds(scope))
            if (scope.startswith(('municipal:executive:29:', 'municipal:legislative:29:'))
                    and not found('diario') and monotonic() < deadline):
                from rebuild.listings.source_ba_imap import qualify as qualify_imap

                accept(qualify_imap, scope, portal, today, bodies, deadline)
        if scope.startswith('municipal:executive:35:') and not found('diario') and monotonic() < deadline:
            from rebuild.listings.dioe_sibling import qualify as qualify_sibling
            accept(qualify_sibling, scope, today, bodies, deadline, fetch, inventory)


def run_one(connection, work, *, registry=ROOTS, fetcher=_fetch, inventory=INVENTORY, supplemental_first=True):
    """Claim one scope, retain source bodies, then atomically settle verified routes."""
    if not 0 < registry.stat().st_size <= 65536:
        raise ValueError('Bounded official discovery roots required')
    policy = json.loads(registry.read_bytes())
    if policy['version'] != 1 or not 1 <= len(policy['roots']) <= 32:
        raise ValueError('Unsupported discovery root policy')
    for rule in policy['roots']:
        if (not rule['scopes'] or any(not applicable(scope) for scope in rule['scopes'])
                or not set(rule['organization_scopes']) <= set(rule['scopes'])
                or canonical_url(rule['url']) != rule['url']):
            raise ValueError('Invalid official root scope')
    from rebuild.listings import supplemental_archive
    if supplemental_first:
        supplemental = supplemental_archive.run_one(connection, work, fetcher, inventory)
        if supplemental is not None:
            return supplemental
    token = uuid4()
    job = _claim(connection,token)
    if job is None:
        if not supplemental_first:
            supplemental = supplemental_archive.run_one(connection, work, fetcher, inventory)
            if supplemental is not None:
                return supplemental
        return {'state':'idle'}
    scope, attempt = job
    wanted = {row[0] for row in connection.execute("""SELECT kind FROM public.dentro_iaia_official_source_discovery
        WHERE scope=%s AND state='pending'""", (scope,))}
    roots = sorted((r for r in policy['roots'] if scope in r['scopes']),key=lambda r:r['url'])
    bodies = work/'source-discovery-bodies'
    bodies.mkdir(mode=0o700,parents=True,exist_ok=True)
    routes, issues = [], []
    deadline = monotonic()+45
    for rule in roots[:4]:
        try:
            found, issue = _read_root(rule,bodies,deadline,fetcher)
            routes.extend(found)
            if issue:
                issues.append(issue)
        except (OSError, ValueError) as error:
            issues.append(str(error)[:240])
    _resolve_demand(connection, scope, wanted, routes, issues, bodies, deadline, fetcher, inventory)
    saved = _settle(connection,scope,token,routes,issues)
    return {'state':'checked' if saved else 'lease_lost','scope':scope,'attempt':attempt,
            'routes':len(routes),'issues':issues}


def _poll_one(args):
    from psycopg import OperationalError
    from rebuild.institutions.sync import connect

    try:
        with connect() as connection:
            return run_one(connection, args.work, registry=args.roots, supplemental_first=args.supplemental_first)
    except (OperationalError, OSError, ValueError) as error:
        if args.interval is None:
            raise
        return {'state':'retry_next_poll','reason':type(error).__name__}


def main():
    """Run bounded discovery claims with one PostgreSQL lease per scope."""
    from argparse import ArgumentParser
    from time import sleep

    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--roots', type=Path, default=ROOTS)
    parser.add_argument('--interval', type=int, choices=range(30,601), metavar='30–600')
    parser.add_argument('--workers', type=int, choices=(1,2), default=1)
    args = parser.parse_args()
    if args.workers > 1 and args.interval is None:
        parser.error('Parallel discovery requires an interval')
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        args.supplemental_first = True
        while True:
            busy = False
            for result in pool.map(_poll_one, [args] * args.workers):
                print(json.dumps(result), flush=True)
                busy |= result['state'] == 'checked'
            if args.interval is None:
                return
            args.supplemental_first = not args.supplemental_first
            sleep(2 if busy else args.interval)


if __name__ == '__main__':
    main()
