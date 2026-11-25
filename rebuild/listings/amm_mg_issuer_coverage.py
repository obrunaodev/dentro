"""Register and attribute AMM-MG originals independently of city-only membership."""

from collections import defaultdict
from datetime import date
from functools import lru_cache
import re

from rebuild.institutions.source import canonical, digest
from rebuild.listings import source_amm_mg as publisher


_HASH = re.compile('[a-f0-9]{64}')
_EDITION = re.compile(re.escape(publisher.STORAGE) + publisher._FILE + r'\.pdf')
_CALENDARS = {publisher.CALENDAR, publisher.CALENDAR + '/extra'}


@lru_cache(maxsize=1)
def locations():
    """Read independent municipal names and applicable MG powers from the official inventory."""
    from rebuild.listings.national_source_leads import INVENTORY, _index

    towns, _, _ = _index(INVENTORY, INVENTORY.stat().st_mtime_ns)
    return {f'municipal:{branch}:31:{code}': (row['name'], row['uf'])
            for code, row in towns.items() if row['uf'] == 'MG' and row['municipal_status'] != 'special_locality'
            for branch in ('executive', 'legislative')}


def _checkpoint(target, day, inputs, receipt, payload):
    expected = [publisher.ROOT_ID, publisher.ROOT, publisher.PROFILE, day.isoformat()]
    return ([target[k] for k in ('root', 'url', 'profile')] == expected[:3]
            and payload.get('root') == publisher.ROOT_ID and payload.get('root_url') == publisher.ROOT
            and payload.get('adapter') == publisher.PROFILE['adapter'] and payload.get('day') == day.isoformat()
            and inputs == digest(canonical(expected)) and receipt == digest(canonical(payload)))


def _documents(payload, day):
    requests = {(r.get('url'), r.get('parent'), r.get('method'), r.get('sha256'))
                for r in payload.get('requests', ()) if r.get('status') == 200
                and isinstance(r.get('sha256'), str) and _HASH.fullmatch(r['sha256'])}
    if not any((url, parent, method) == (publisher.ROOT, None, 'GET') for url, parent, method, _ in requests):
        return
    stamp = day.isoformat()
    calendars = {(row.get('url'), row.get('sha256')) for row in payload.get('archive_coverage', ())
                 if row.get('date') == stamp and row.get('url') in _CALENDARS
                 and (row['url'], publisher.ROOT, 'POST', row.get('sha256')) in requests}
    for doc in payload.get('original_documents', ()):
        listing, source, number = (doc.get(k) for k in ('listing_url', 'url', 'number'))
        if (doc.get('kind') == 'official_gazette' and doc.get('date') == stamp
                and isinstance(source, str) and _EDITION.fullmatch(source)
                and isinstance(number, str) and re.fullmatch(publisher._NUMBER, number)
                and isinstance(doc.get('page_text_sha256'), str) and _HASH.fullmatch(doc['page_text_sha256'])
                and (listing, doc.get('listing_sha256')) in calendars
                and (source, listing, 'GET', doc.get('document_sha256')) in requests):
            yield doc


def _issuer_index(places):
    candidates = defaultdict(set)
    for scope, place in places.items():
        level, branch, state, _ = scope.split(':')
        if (level, state, place[1]) == ('municipal', '31', 'MG'):
            for label in publisher.issuer_labels(branch, place[0]):
                candidates[label].add(scope)
    return {label: next(iter(scopes)) for label, scopes in candidates.items() if len(scopes) == 1}


@lru_cache(maxsize=1)
def _official_issuer_index():
    return _issuer_index(locations())


def witnesses(day, payload, places=None):
    """Match printed and retained issuer, act and page evidence to each exact local scope."""
    index = _official_issuer_index() if places is None else _issuer_index(places)
    for doc in _documents(payload, day):
        for label, issuer in doc['issuers'].items():
            scope, page, code = index.get(label), issuer.get('page'), issuer.get('article_code')
            if (scope is None or type(page) is not int or type(doc.get('pages')) is not int
                    or not 1 <= page <= doc['pages'] or not isinstance(code, str)
                    or not re.fullmatch(r'[A-Z0-9]{8,32}', code)):
                continue
            yield scope, {'verification': publisher.PROOF, 'root': publisher.ROOT, 'day': day.isoformat(),
                          'branch': scope.split(':')[1], 'label': label, 'issuer_page': page, 'article_code': code,
                          'issue': doc['number'], 'listing_url': doc['listing_url'], 'listing_sha256': doc['listing_sha256'],
                          'original_url': doc['url'], 'original_sha256': doc['document_sha256']}


def _valid_prior(scope, proof, places):
    place, branch = places.get(scope), scope.split(':')[1]
    if (place is None or place[1] != 'MG' or proof.get('branch') != branch or proof.get('root') != publisher.ROOT
            or proof.get('verification') != publisher.PROOF or proof.get('listing_url') not in _CALENDARS
            or proof.get('label') not in publisher.issuer_labels(branch, place[0])):
        return False
    try:
        date.fromisoformat(proof['day'])
    except (KeyError, TypeError, ValueError):
        return False
    return (isinstance(proof.get('original_url'), str) and _EDITION.fullmatch(proof['original_url'])
            and isinstance(proof.get('issue'), str) and re.fullmatch(publisher._NUMBER, proof['issue'])
            and type(proof.get('issuer_page')) is int and proof['issuer_page'] > 0
            and isinstance(proof.get('article_code'), str) and re.fullmatch(r'[A-Z0-9]{8,32}', proof['article_code'])
            and all(isinstance(proof.get(k), str) and _HASH.fullmatch(proof[k])
                    for k in ('original_sha256', 'listing_sha256')))


def attested_issuers(target, day, inputs, receipt, payload, proofs, places):
    """Expose a checked scope only when the completed observation contains its own printed issuer."""
    if (payload.get('state') != 'checked' or payload.get('gaps') != []
            or not _checkpoint(target, day, inputs, receipt, payload)):
        return
    prior = {scope: proof for scope, sha, proof in proofs
             if sha == digest(canonical(proof)) and _valid_prior(scope, proof, places)}
    for scope, current in witnesses(day, payload, places):
        if scope not in prior:
            continue
        proof = prior[scope]
        if ((proof['day'], proof['issue']) == (current['day'], current['issue'])
                and any(proof[k] != current[k] for k in ('original_url', 'original_sha256', 'issuer_page',
                                                       'label', 'article_code'))):
            continue
        yield scope, current['original_url'], current['original_sha256'], current['issuer_page']


def register(connection, day, rows):
    """Record exact first-time AMM-MG relationships in the live source registry."""
    from rebuild.listings.source_url_registry import _record

    key = 'shared-amm-mg:' + digest(publisher.ROOT.encode())
    added = []
    with connection.transaction():
        connection.execute('SELECT pg_advisory_xact_lock(1313093)')
        known = {scope for scope, in connection.execute("""SELECT DISTINCT scope
            FROM public.dentro_iaia_official_source_history WHERE kind='diario' AND url=%s
            AND evidence->>'verification'=%s""", (publisher.ROOT, publisher.PROOF))}
        for scope, evidence in rows:
            if scope not in known:
                _record(connection, [scope], 'diario', key, day, publisher.ROOT, evidence)
                known.add(scope)
                added.append(scope)
    return added


def register_checkpoint(connection, day, target, saved):
    """Register positively witnessed originals from a current AMM-MG date checkpoint."""
    if saved is None:
        return
    _, inputs, receipt, payload = saved
    if payload.get('state') in ('checked', 'partial') and _checkpoint(target, day, inputs, receipt, payload):
        register(connection, day, witnesses(day, payload))
