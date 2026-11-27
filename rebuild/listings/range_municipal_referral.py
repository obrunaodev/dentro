"""Qualify the dated PDF reader for exact municipal portal referrals."""

from datetime import date
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import dates, normalized
from rebuild.institutions.source import canonical, digest
from rebuild.listings.scope_policy import applicable


QUALIFICATION = 'issuer_portal_and_dated_edition'
PROTOCOL = 'scoped-edition-daily'
_ISSUER = {'executive':'prefeitura municipal de ', 'legislative':'camara municipal de '}
_CONTENT_GAPS = {'native_pdf_text_missing', 'edition_scan_body_unresolved', 'edition_scan_screening_deferred'}


def journal_for(listing, scope, portal):
    """Bind a city-named journal to the issuing portal through its own archive heading and title."""
    from rebuild.inventory.municipal_portals import issuer_in_title
    from rebuild.listings.national_source_leads import municipal_identity, municipal_uf
    from rebuild.listings.range_archive import read_archive_html

    issuer, uf = municipal_identity(scope), municipal_uf(scope)
    host = urlsplit(portal).netloc
    from rebuild.listings import dioe_archive
    if issuer and dioe_archive.TENANT.fullmatch(listing.url):
        city = normalized(issuer).removeprefix(_ISSUER['executive'])
        return dioe_archive.journal(listing, scope, city, portal)
    if (not scope.startswith('municipal:executive:') or not issuer or not uf
            or not host.endswith('.' + uf.lower() + '.gov.br') or urlsplit(listing.url).netloc != host):
        return None
    if urlsplit(listing.url).path.rstrip('/').endswith('/semanario-digital'):
        from rebuild.listings import weekly_journal
        return weekly_journal.journal(listing, scope, issuer, portal)
    city = normalized(issuer).removeprefix(_ISSUER['executive'])
    pattern = (r'diario oficial (?:do municipio|municipal|da estancia (?:turistica|balnearia|hidromineral)) de '
               + re.escape(city))
    headings = {'h1': set(), 'title': set()}
    for node in read_archive_html(listing).nodes:
        if node['tag'] in headings:
            text = ' '.join(node['text'])
            if 0 < len(text) < 400:
                headings[node['tag']].add(normalized(text))
    if len(headings['h1']) != 1 or len(headings['title']) != 1:
        return None
    name, title = next(iter(headings['h1'])), next(iter(headings['title']))
    if re.fullmatch(pattern, name) and re.split(r'\s+[-|–—]\s+', title)[0] == name and issuer_in_title(issuer, title):
        return {'title': name, 'scope': scope, 'issuer_portal': portal, 'archive': listing.url}
    return None


def attest_listing(listing, profile):
    """Recheck the enrolled first-party journal title and territorial owner on each dated listing."""
    expected = profile['edition_journal']
    if (not isinstance(expected, dict) or not isinstance(expected.get('issuer_portal'), str)
            or expected != journal_for(listing, profile['edition_scope'], expected['issuer_portal'])):
        raise ValueError('Municipal journal archive ownership changed')


def edition_gaps(result, original):
    """Separate missing dated originals from incomplete text on a retained edition."""
    originals = {row['edition_url']:row['edition_sha256'] for row in result['editions']}
    content = {}
    for gap in result['gaps']:
        if gap['reason'] not in _CONTENT_GAPS or gap.get('url') not in originals:
            return originals, content, gap['reason']
        content[gap['reason']] = content.get(gap['reason'], 0) + 1
    missing = originals.get(original.url) != digest(original.raw)
    return originals, content, 'original_missing_from_daily_reader' if missing else None


def masthead(pages, route, day):
    """Check the complete municipality and power in the masthead before any numbered act."""
    banner = []
    for line in pages[0].splitlines()[:15]:
        line = normalized(line).strip(' -|')
        if re.match(r'^(?:atos? (?:d[oa]s?|oficiais)\b|(?:decreto|portaria|resolucao|edital|lei)\s+(?:n[º°o.]|\d))', line):
            break
        banner.append(line)
    journal = route.get('edition_journal')
    named = False
    if journal and journal['scope'] == route['scope']:
        # A municipality-named journal establishes the edition source, never the author of an act.
        lines = [line for line in banner if line]
        named = any(' '.join(lines[:i]) == journal['title'] for i in range(1, min(4, len(lines)) + 1))
    if ((not named and normalized(route['edition_issuer']) not in banner) or dates('\n'.join(banner)) != {day.isoformat()}
            or not any(re.search(r'\bdiario (?:oficial|da justica|de justica|eletronico|legislativo)\b', line)
                       for line in banner)):
        raise ValueError('Municipal edition masthead has no exact issuer and publication date')
    return day.isoformat()


def prove(scope, authority, listing, original, day, bodies, deadline, fetch, *, journal=None):
    """Replay discovery bytes through the daily reader and require all advertised editions."""
    from rebuild.listings.range_directory_edition import scan

    if not (scope.startswith('municipal:') and applicable(scope)):
        return {'state':'held','reason':'unsupported_scope'}
    def read(url, **options):
        if url == listing.url:
            return listing
        if url == original.url:
            return original
        return fetch(url, deadline)
    read.directory = bodies
    try:
        profile = {'edition_scope':scope, 'edition_issuer':authority}
        if journal:
            profile['edition_journal'] = journal
        result = scan(listing.url, day, read, profile, deadline)
    except (ValueError, OSError) as error:
        return {'state':'held', 'reason':str(error)[:180]}
    originals, content, reason = edition_gaps(result, original)
    if reason:
        return {'state':'held', 'reason':reason}
    return {'state':'ready', 'protocol':PROTOCOL, 'scope':scope, 'edition_day':day.isoformat(),
            'issuer':normalized(authority), 'listing_sha256':digest(listing.raw), 'originals':originals,
            **({'content_gaps': content} if content else {}), **({'edition_journal': journal} if journal else {})}


def enroll(connection, scope, first_day, lookback, *, only_url=None, window=None):
    """Schedule only archives whose exact authority and complete discovery edition passed the reader."""
    from rebuild.listings import daily_store
    from rebuild.listings.national_source_leads import INVENTORY, _index
    from rebuild.listings.source_url_registry import current

    if not (applicable(scope) and scope.startswith('municipal:') and type(lookback) is int and 1 <= lookback <= 31):
        raise ValueError('Expected municipal authority and bounded lookback')
    _, power, _, city = scope.split(':')
    town = _index(INVENTORY, INVENTORY.stat().st_mtime_ns)[0].get(city)
    if town is None:
        raise ValueError('Municipal identity missing from the geographic register')
    issuer = _ISSUER[power] + normalized(town['name'])
    sources = current(connection, scope)
    portals = {(url, row.get('root_sha256')) for kind, url, row in sources if kind == 'orgao'}
    schedules = []
    for kind, url, proof in sources:
        if kind != 'diario' or proof.get('verification') != QUALIFICATION or only_url not in (None, url):
            continue
        ready = proof.get('daily_reader')
        if not isinstance(ready, dict) or not isinstance(ready.get('originals'), dict):
            raise ValueError('Municipal archive has no complete source-bound daily reader proof')
        originals = ready['originals']
        allowed_portals = portals
        if proof.get('referral') == 'sibling_municipal_journal':
            from rebuild.listings.national_source_leads import municipal_peer
            from rebuild.listings.dioe_archive import TENANT
            peer = municipal_peer(scope)
            if (not TENANT.fullmatch(url) or not scope.startswith('municipal:executive:35:')
                    or ready.get('edition_journal',{}).get('sibling_scope') != peer):
                raise ValueError('Municipal journal sibling does not match the enrolled jurisdiction')
            allowed_portals = {(url,row.get('root_sha256')) for kind,url,row in current(connection,peer) if kind == 'orgao'}
        if ((proof.get('issuer_portal'), proof.get('issuer_portal_sha256')) not in allowed_portals
                or ready.get('state') != 'ready' or ready.get('protocol') != PROTOCOL or ready.get('scope') != scope
                or proof.get('root') != url or normalized(proof.get('authority','')) != issuer or ready.get('issuer') != issuer
                or not isinstance(proof.get('edition_day'), str) or ready.get('edition_day') != proof['edition_day']
                or not 0 <= (first_day-date.fromisoformat(proof['edition_day'])).days <= 30
                or not all(isinstance(proof.get(k), str) and re.fullmatch(r'[0-9a-f]{64}', proof[k])
                           for k in ('listing_sha256','original_sha256','issuer_portal_sha256'))
                or ready.get('listing_sha256') != proof['listing_sha256'] or proof.get('root_sha256') != proof['listing_sha256']
                or originals.get(proof.get('original_url')) != proof['original_sha256']):
            raise ValueError('Municipal archive has no complete source-bound daily reader proof')
        identity = 'municipal-edition-'+digest(canonical([scope,url]))[:40]
        root = {'id':identity,'kind':'publication_directory','scope':scope,'branch':power}
        profile = {'adapter':'portal','protocol':PROTOCOL,'hosts':[urlsplit(url).hostname],
                   'edition_scope':scope,'edition_issuer':issuer}
        if journal := ready.get('edition_journal'):
            from rebuild.listings import dioe_archive
            fields = {'scope','title','archive','issuer_portal'}
            if dioe_archive.TENANT.fullmatch(url):
                fields.add('dioe_client')
                profile['hosts'].append('dosp.com.br')
            if isinstance(journal, dict) and journal.get('format') == 'wordpress_weekly_journal':
                fields.add('format')
            if proof.get('referral') == 'sibling_municipal_journal':
                fields.add('sibling_scope')
            if (not isinstance(journal, dict) or set(journal) != fields
                    or journal['issuer_portal'] != proof['issuer_portal'] or journal['archive'] != url
                    or journal['scope'] != scope or proof.get('referral') not in ('official_portal_referral','sibling_municipal_journal')):
                raise ValueError('Municipal journal lacks its owning portal referral')
            profile['edition_journal'] = journal
        target = {'root':root,'profile':profile,'url':url,'lookback':lookback}
        schedules.append(daily_store.enroll(connection,'range',identity,target,first_day,window=window,proof=proof))
    return schedules
