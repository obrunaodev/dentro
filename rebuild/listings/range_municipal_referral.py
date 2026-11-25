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


def masthead(pages, route, day):
    """Check the complete municipality and power in the masthead before any numbered act."""
    banner = []
    for line in pages[0].splitlines()[:15]:
        line = normalized(line).strip(' -|')
        if re.match(r'^(?:atos? (?:d[oa]s?|oficiais)\b|(?:decreto|portaria|resolucao|edital|lei)\s+(?:n[º°o.]|\d))', line):
            break
        banner.append(line)
    if (normalized(route['edition_issuer']) not in banner or dates('\n'.join(banner)) != {day.isoformat()}
            or not any(re.search(r'\bdiario (?:oficial|da justica|de justica|eletronico|legislativo)\b', line)
                       for line in banner)):
        raise ValueError('Municipal edition masthead has no exact issuer and publication date')
    return day.isoformat()


def prove(scope, authority, listing, original, day, bodies, deadline, fetch):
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
        result = scan(listing.url, day, read, {'edition_scope':scope, 'edition_issuer':authority}, deadline)
    except (ValueError, OSError) as error:
        return {'state':'held', 'reason':str(error)[:180]}
    originals = {row['edition_url']:row['edition_sha256'] for row in result['editions']}
    if result['gaps'] or originals.get(original.url) != digest(original.raw):
        reason = next((r['reason'] for r in result['gaps']), 'original_missing_from_daily_reader')
        return {'state':'held', 'reason':reason}
    return {'state':'ready', 'protocol':PROTOCOL, 'scope':scope, 'edition_day':day.isoformat(),
            'issuer':normalized(authority), 'listing_sha256':digest(listing.raw), 'originals':originals}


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
        if ((proof.get('issuer_portal'), proof.get('issuer_portal_sha256')) not in portals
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
        target = {'root':root,'profile':profile,'url':url,'lookback':lookback}
        schedules.append(daily_store.enroll(connection,'range',identity,target,first_day,window=window,proof=proof))
    return schedules
