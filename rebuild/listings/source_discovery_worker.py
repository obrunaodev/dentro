"""Resolve missing public routes from reviewed official directory roots."""
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.institutions.source import digest
from rebuild.listings.national_source_leads import INVENTORY, institution_candidates, publisher_candidates
from rebuild.listings.range_http import _one_request, retain
from rebuild.listings.scope_policy import applicable
from rebuild.listings.source_url_registry import _record


ROOTS = Path(__file__).with_name('source_discovery_roots.json')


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
    return _one_request(url,'GET',None,{},3*1024*1024,deadline,contexts={})


def _authority(url):
    return urlsplit(url).hostname.removeprefix('www.')


def _probe(url, evidence_dir, deadline, fetch):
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


def _inventory_routes(scope, bodies, deadline, fetch, inventory=INVENTORY):
    from rebuild.listings.scout_organizer import _ReferralHTML, _parse_referral_html, _text

    class PortalIdentityHTML(_ReferralHTML):
        def handle_starttag(self, tag, attrs):
            # Portal qualification uses the issuer heading, so layout IDs carry no evidence.
            if tag == 'div':
                attrs = [(key, value) for key, value in attrs if key != 'id']
            super().handle_starttag(tag, attrs)

    candidates = institution_candidates(scope, inventory)
    issues = []
    for candidate in candidates:
        try:
            proof = _probe(candidate['url'], bodies, deadline, fetch)
            if 'sha256' not in proof:
                raise ValueError('inventory_portal_unavailable')
            page = _parse_referral_html((bodies / proof['sha256']).read_bytes(), PortalIdentityHTML)
            marker = normalized(candidate['authority'])
            titles = [normalized(_text(node)) for node in page.nodes
                      if node['tag'] in ('title', 'h1', 'h2') and len(_text(node)) < 300]
            titles.extend(normalized(node['attrs']['content']) for node in page.nodes
                          if node['tag'] == 'meta' and node['attrs'].get('name') == 'description'
                          and 0 < len(node['attrs'].get('content', '')) < 300)
            if not any(re.search(r'(?<!\w)' + re.escape(marker) + r'(?!\w)', title) for title in titles):
                raise ValueError('inventory_portal_authority_unverified')
            return [('orgao', proof['url'], [scope], {
                **candidate, 'root': proof['url'], 'root_sha256': proof['sha256'],
                'verification': 'official_directory_and_live_portal',
            })], issues
        except (OSError, ValueError) as error:
            issues.append(str(error)[:240])
    return [], issues or ['official_root_unqualified']


def _inventory_publishers(scope, today, bodies, deadline, fetch, inventory=INVENTORY):
    from rebuild.listings import source_amm_mt, source_ciga, source_gazette_witness, source_sigpub
    from rebuild.listings.range_http import CIGA_SIGNED_PDF_LIMIT

    def ciga_fetch(url, deadline):
        if re.fullmatch(r'https://s3cache[.]dom[.]sc[.]gov[.]br/edicoes/20[0-9]{2}/'
                        r'(?:0[1-9]|1[0-2])/[0-9]+_edicao_[0-9]+_assinada[.]pdf', url):
            return _one_request(url, 'GET', None, {}, CIGA_SIGNED_PDF_LIMIT, deadline, contexts={})
        return fetch(url, deadline)

    routes, issues = [], []
    readers = {'sigpub': source_sigpub, 'gazette-witness': source_gazette_witness,
               'ciga': source_ciga, 'amm-mt': source_amm_mt}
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
            SELECT DISTINCT q.scope FROM public.dentro_iaia_official_source_discovery q
            WHERE q.state='pending' AND NOT EXISTS (
                SELECT 1 FROM public.dentro_iaia_source_discovery_attempt a WHERE a.scope=q.scope)
            ORDER BY q.scope LIMIT 32 ON CONFLICT DO NOTHING''')
        return connection.execute('''WITH due AS (
            SELECT a.scope FROM public.dentro_iaia_source_discovery_attempt a
            WHERE a.next_attempt<=clock_timestamp() AND EXISTS (
                SELECT 1 FROM public.dentro_iaia_official_source_discovery q WHERE q.scope=a.scope AND q.state='pending')
            ORDER BY a.next_attempt,a.scope FOR UPDATE OF a SKIP LOCKED LIMIT 1
        ) UPDATE public.dentro_iaia_source_discovery_attempt a SET lease=%s,
          attempts=attempts+1,next_attempt=clock_timestamp()+interval '2 minutes'
          FROM due WHERE a.scope=due.scope RETURNING a.scope, a.attempts''',(token,)).fetchone()


def _settle(connection, scope, token, routes, issues):
    with connection.transaction():
        done = connection.execute('''UPDATE public.dentro_iaia_source_discovery_attempt
            SET lease=NULL,next_attempt=clock_timestamp()+interval '1 day',receipt=%s
            WHERE scope=%s AND lease=%s AND next_attempt>clock_timestamp()''',
            (Jsonb({'issues':issues,'urls':sorted({r[1] for r in routes})}),scope,token))
        if not done.rowcount:
            return False
        day, = connection.execute("SELECT (clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date").fetchone()
        for kind,url,scopes,proof in routes:
            if not scopes:
                continue
            key = 'discovery:'+digest(proof['root'].encode())
            _record(connection,scopes,kind,key,day,url,proof)
    return True


def run_one(connection, work, *, registry=ROOTS, fetcher=_fetch, inventory=INVENTORY):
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
    token = uuid4()
    job = _claim(connection,token)
    if job is None:
        return {'state':'idle'}
    scope, attempt = job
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
    if not any(kind == 'orgao' and scope in scopes for kind, _, scopes, _ in routes):
        try:
            found, gaps = _inventory_routes(scope,bodies,deadline,fetcher,inventory)
        except (OSError, ValueError) as error:
            found, gaps = [], [str(error)[:240]]
        routes.extend(found)
        issues.extend(gaps)
    if not any(kind == 'diario' and scope in scopes for kind, _, scopes, _ in routes):
        today, = connection.execute("SELECT (clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date").fetchone()
        try:
            found, gaps = _inventory_publishers(scope,today,bodies,deadline,fetcher,inventory)
        except (OSError, ValueError) as error:
            found, gaps = [], [str(error)[:240]]
        routes.extend(found)
        issues.extend(gaps)
    saved = _settle(connection,scope,token,routes,issues)
    return {'state':'checked' if saved else 'lease_lost','scope':scope,'attempt':attempt,
            'routes':len(routes),'issues':issues}


def main():
    """Run one discovery claim or poll in a dedicated worker container."""
    from argparse import ArgumentParser
    from time import sleep

    from psycopg import OperationalError
    from rebuild.listings.runner import connect

    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--work',type=Path,required=True)
    parser.add_argument('--roots',type=Path,default=ROOTS)
    parser.add_argument('--interval',type=int,choices=range(30,601),metavar='30–600')
    args = parser.parse_args()
    while True:
        try:
            with connect() as connection:
                result = run_one(connection,args.work,registry=args.roots)
        except (OperationalError, OSError, ValueError) as error:
            if args.interval is None:
                raise
            result = {'state':'retry_next_poll','reason':type(error).__name__}
        print(json.dumps(result),flush=True)
        if args.interval is None:
            return
        sleep(args.interval)


if __name__ == '__main__':
    main()
