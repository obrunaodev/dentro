"""Check one verified Caderno Municípios issuer against each official publication date."""

from datetime import date, datetime
import fcntl
import json
import re
from zoneinfo import ZoneInfo

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import canonical, digest
from rebuild.listings import source_sp_doe as source
from rebuild.listings.range_content import PUBLICATION
from rebuild.listings.range_http import retain


def qualified_entity(scope, proof):
    """Resolve current publisher evidence against the exact municipal IBGE scope."""
    from rebuild.listings.national_source_leads import INVENTORY, _index

    if (not re.fullmatch(r'municipal:(?:executive|legislative):35:35[0-9]{5}', scope)
            or proof.get('verification') != source.QUALIFICATION):
        raise ValueError('DOESP qualification disagrees with its scheduled municipal scope')
    _, branch, _, code = scope.split(':')
    town = _index(INVENTORY, INVENTORY.stat().st_mtime_ns)[0].get(code)
    if (not town or town['uf'] != 'SP' or proof['root'] != source.ROOT or proof['scope'] != scope
            or proof['branch'] != branch or normalized(proof['city']) != normalized(town['name'])
            or normalized(proof['authority']) != source._BRANCHES[branch] + normalized(town['name'])
            or not source._UUID.fullmatch(proof['issuer_id'])
            or not all(re.fullmatch(r'[a-f0-9]{64}', proof[key]) for key in ('listing_sha256', 'original_sha256'))):
        raise ValueError('DOESP qualification disagrees with its scheduled municipal scope')
    return {'city': proof['city'], 'branch': proof['branch'], 'issuer_id': proof['issuer_id']}


def enroll(connection, scope, first_day, lookback, *, only_url=None, window=None):
    """Enroll an exact scope only while its date- and issuer-qualified original is current."""
    from rebuild.listings.daily_store import enroll as enroll_daily
    from rebuild.listings.source_url_registry import current

    if (not re.fullmatch(r'municipal:(?:executive|legislative):35:35[0-9]{5}', scope)
            or type(first_day) is not date or type(lookback) is not int or not 1 <= lookback <= 31):
        raise ValueError('DOESP requires a São Paulo municipal scope and 1–31 day lookback')
    keys = []
    for kind, url, proof in current(connection, scope, as_of=first_day):
        if (kind != 'diario' or url != source.ROOT or only_url not in (None, url)
                or proof.get('verification') != source.QUALIFICATION):
            continue
        if not 0 <= (first_day - date.fromisoformat(proof['edition_day'])).days <= source.MAX_WITNESS_AGE + 1:
            raise ValueError('DOESP qualification edition is outside the active archive sample')
        entity = qualified_entity(scope, proof)
        identity = 'sp-doe-' + digest(canonical([scope, url]))[:40]
        root = {'id': identity, 'kind': 'publication_directory', 'scope': scope, 'branch': entity['branch']}
        profile = {'adapter': 'portal', 'protocol': source.PROTOCOL, 'entity': entity,
                   'hosts': ['www.doe.sp.gov.br', 'do-api-web-search.doe.sp.gov.br']}
        target = {'root': root, 'url': url, 'profile': profile, 'lookback': lookback}
        keys.append(enroll_daily(connection, 'range', identity, target, first_day, window=window, proof=proof))
    return keys


def _shared(fetch, url, stamp, parent=None):
    cache = fetch.directory / '.sp-doe-shared'
    cache.mkdir(exist_ok=True)
    key = (url, 'GET', False)
    with (cache / digest(url.encode())).open('a+b') as state:
        fcntl.flock(state, fcntl.LOCK_EX)
        state.seek(0)
        try:
            day, sha, headers = json.loads(state.read(4096))
            if (day == stamp and re.fullmatch(r'[a-f0-9]{64}', sha) and isinstance(headers, dict)
                    and (fetch.directory / sha).is_file()):
                fetch.cache[key] = (sha, headers)
        except (TypeError, ValueError):
            pass
        response = fetch(url, parent=parent)
        if response.url == url and response.status == 200 and key in fetch.cache:
            state.seek(0)
            state.truncate()
            state.write(canonical([stamp, *fetch.cache[key]]))
        return response


def _retain_media(fetch, response):
    # The shared HTTP receipt only stores bytes, so record the API header needed at signed replay.
    fetch.receipts[-1]['content_type'] = response.headers.get('content-type', '')
    return response


def _listing(root, day, fetch):
    stamp = datetime.now(ZoneInfo('America/Sao_Paulo')).date().isoformat()
    # Share observations only within one local day so corrected editions are still re-read.
    source.verify_root(_shared(fetch, root, stamp))
    return _retain_media(fetch, _shared(fetch, source.listing_url(day), stamp, parent=root))


def scan(root, day, fetch, profile):
    """Read all direct originals published by the bound municipality and power on one date."""
    if root != source.ROOT:
        raise ValueError('DOESP reader root differs from its qualification')
    listing = _listing(root, day, fetch)
    entity = profile['entity']
    rows = [act for act in source.listing(day, listing)
            if act.branch == entity['branch'] and normalized(act.city) == normalized(entity['city'])]
    documents, publications, gaps = [], [], []
    for act in rows:
        try:
            if act.issuer_id != entity['issuer_id']:
                raise ValueError('DOESP issuer identity changed')
            original = _retain_media(fetch, fetch(act.url, parent=listing.url))
            auth_code, text = source.original(act, original)
        except (OSError, ValueError) as error:
            gaps.append({'date': act.day, 'url': act.url, 'reason': str(error)[:180]})
            continue
        item = {'url': act.url, 'public_url': source.PUBLIC + act.slug, 'date': act.day, 'kind': 'json_article',
                'title': act.title, 'auth_code': auth_code, 'document_sha256': retain(fetch.directory, original.raw),
                'text_sha256': retain(fetch.directory, text.encode())}
        documents.append(item)
        if any(PUBLICATION.search(normalized(text[i:i + 32064])) for i in range(0, len(text), 32000)):
            publications.append(item)
    return {'editions': [], 'publications': publications, 'original_documents': documents, 'gaps': gaps,
            'archive_coverage': [{'date': day.isoformat(), 'url': listing.url, 'sha256': digest(listing.raw),
                                  'issuer_acts': len(rows)}]}
