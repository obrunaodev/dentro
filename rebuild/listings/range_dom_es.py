"""Acquire one municipality and power from a shared, dated DOM/ES edition."""

from datetime import datetime
import fcntl
import json
import re
from zoneinfo import ZoneInfo

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import canonical, digest
from rebuild.listings import source_dom_es as dom
from rebuild.listings.range_content import PUBLICATION, _pdf_text
from rebuild.listings.range_http import retain
from rebuild.listings.scope_policy import applicable


def enroll(connection, scope, first_day, lookback, *, only_url=None, window=None):
    """Enroll a single issuer after checking its current verified original against IBGE."""
    from rebuild.listings import daily_store
    from rebuild.listings.national_source_leads import INVENTORY, _index
    from rebuild.listings.source_url_registry import current

    if (not applicable(scope) or not scope.startswith('municipal:')
            or type(lookback) is not int or not 1 <= lookback <= 31):
        raise ValueError('A municipal scope and 1–31 day lookback are required')
    _, branch, _, city = scope.split(':')
    towns, _, _ = _index(INVENTORY, INVENTORY.stat().st_mtime_ns)
    town = towns.get(city, {})
    keys = []
    for kind, url, proof in current(connection, scope):
        if (kind != 'diario' or url != dom.ROOT or only_url not in (None, url)
                or proof.get('verification') != 'dated_municipal_edition_and_original'):
            continue
        if (town.get('uf') != 'ES' or normalized(town['name']) != normalized(proof['city'])
                or proof['branch'] != branch or proof.get('root') != url):
            raise ValueError('dom_es_enrollment_scope_mismatch')
        identity = 'dom-es-' + digest(canonical([scope, url]))[:40]
        profile = {'adapter': 'portal', 'protocol': 'dom-es-daily', 'hosts': ['ioes.dio.es.gov.br'],
                   'entity': {'city': town['name'], 'branch': branch}}
        target = {'root': {'id': identity, 'kind': 'publication_directory', 'scope': scope, 'branch': branch},
                  'url': url, 'lookback': lookback, 'profile': profile}
        keys.append(daily_store.enroll(connection, 'range', identity, target, first_day, window=window, proof=proof))
    return keys


def _shared(fetch, url, parent=None):
    # Jobs have distinct issuer scopes, but the official calendar and edition index are identical.
    # Pin those shared bytes for one local observation day; fresh acquisition resumes the next day.
    folder = fetch.directory / '.dom-es-shared'
    folder.mkdir(exist_ok=True)
    today = datetime.now(ZoneInfo('America/Sao_Paulo')).date().isoformat()
    key = (url, 'GET', False)
    with (folder / digest(url.encode())).open('a+b') as state:
        fcntl.flock(state, fcntl.LOCK_EX)
        state.seek(0)
        try:
            stamp, sha, headers = json.loads(state.read(4096))
            if (stamp == today and re.fullmatch('[a-f0-9]{64}', sha) and isinstance(headers, dict)
                    and (fetch.directory / sha).is_file()):
                fetch.cache[key] = (sha, headers)
        except (ValueError, TypeError):
            pass
        response = fetch(url, parent=parent)
        if response.url == url and response.status == 200 and key in fetch.cache:
            state.seek(0)
            state.truncate()
            state.write(canonical([today, *fetch.cache[key]]))
        return response


def _original_item(row, evidence, deadline):
    raw = (evidence / row['original_sha256']).read_bytes()
    if row['type'] == 'html':
        text = dom.original_html_text(raw)
    else:
        text = '\n'.join(_pdf_text(raw, deadline))
        if len(text.split()) < 12:
            raise ValueError('dom_es_original_requires_extraction')
    item = {'url': row['original_url'], 'date': row['edition_day'], 'kind': row['type'] + '_article',
            'document_sha256': row['original_sha256'], 'text_sha256': retain(evidence, text.encode())}
    relevant = any(PUBLICATION.search(normalized(text[i:i+32064])) for i in range(0, len(text), 32000))
    return item, relevant


def scan(root, day, fetch, profile, deadline):
    """Inspect all original acts for the bound municipality and power for one date."""
    if root != dom.ROOT:
        raise ValueError('dom_es_root_mismatch')
    _shared(fetch, root)
    listings, seen, gaps, documents, publications = [], set(), [], [], []
    def request(url, _deadline):
        if '/edicoes_from_data/' in url or '/view_html_diario/' in url:
            response = _shared(fetch, url, listings[0]['url'] if '/view_html_diario/' in url else root)
            listings.append({'url': url, 'sha256': digest(response.raw)})
            return response
        act, edition = url.removesuffix('.json').split('/')[-2:]
        parent = (dom.ORIGIN + '/portal/visualizacoes/view_html_diario/' + edition if url.endswith('.json')
                  else dom.ORIGIN + f'/apifront/portal/edicoes/publicacoes_ver_info/{act}/{edition}.json')
        return fetch(url, parent=parent)
    for row in dom.witnesses(day, fetch.directory, deadline, request):
        entity = profile['entity']
        if row['branch'] != entity['branch'] or normalized(row['city']) != normalized(entity['city']):
            continue
        key = (row['edition'], row['act'])
        if key in seen:
            continue
        seen.add(key)
        try:
            proof = dom.original(row, fetch.directory, deadline, request)
            item, relevant = _original_item(proof, fetch.directory, deadline)
            documents.append(item)
            if relevant:
                publications.append(item)
        except (OSError, ValueError) as exc:
            gaps.append({'url': row['contents_url'], 'act': row['act'], 'date': day.isoformat(), 'reason': str(exc)[:180]})
    return {'editions': [], 'publications': publications, 'original_documents': documents, 'gaps': gaps,
            'archive_coverage': [{'date': day.isoformat(), 'pages': listings, 'issuer_acts': len(seen)}]}
