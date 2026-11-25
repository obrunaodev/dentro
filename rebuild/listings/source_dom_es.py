"""Read the official DOM/ES dated edition, issuer index and individual original."""

from datetime import date, timedelta
from functools import lru_cache
import gzip
from html.parser import HTMLParser
import json
import re

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import digest
from rebuild.listings.range_http import retain


ORIGIN = 'https://ioes.dio.es.gov.br'
ROOT = ORIGIN + '/dom'
_BASE = ORIGIN + '/apifront/portal/edicoes/'
_BRANCHES = {'prefeituras': 'executive', 'camaras': 'legislative'}


@lru_cache(maxsize=2)
def _capture(path, mtime_ns):
    with gzip.open(path) as stream:
        raw = stream.read(1024*1024 + 1)
    if len(raw) > 1024*1024:
        raise ValueError('dom_es_source_capture_too_large')
    result = json.loads(raw)
    if result['schema_version'] != 1 or result['root'] != ROOT:
        raise ValueError('dom_es_source_capture_unverified')
    return result['scopes']


def candidate(path, scope, name):
    """Return only a captured lead for the exact IBGE municipality and branch."""
    row = _capture(path, path.stat().st_mtime_ns).get(scope)
    if (row and scope.split(':')[1] == row['branch'] and normalized(row['city']) == normalized(name)
            and row['root'] == ROOT):
        return {'provider': 'dom-es', 'branch': row['branch'], 'city': row['city'],
                'edition_day': row['edition_day'], 'search_url': ROOT, 'label': name}


def _read(url, evidence, deadline, fetch):
    response = fetch(url, deadline)
    if response.url != url or response.status != 200 or not response.raw:
        raise ValueError('dom_es_official_response_unavailable')
    # Signed replay already authenticated these bytes against the read-only evidence store.
    return response.raw, digest(response.raw) if evidence is None else retain(evidence, response.raw)


def _positive(value):
    return type(value) in (str, int) and bool(re.fullmatch(r'[1-9][0-9]{0,11}', str(value)))


class _Contents(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.trail, self.acts = [], []
        self.in_folder = False
        self.tree, self.municipal_folders = False, 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if len(a) != len(attrs):
            raise ValueError('dom_es_ambiguous_attributes')
        if tag == 'ul' and a.get('id') == 'tree':
            self.tree = True
        if tag == 'li':
            self.trail.append('')
        if tag == 'span':
            self.in_folder = a.get('class') == 'folder'
        if tag != 'a' or a.get('class') != 'linkMateria' or len(self.trail) < 2:
            return
        branch = _BRANCHES.get(normalized(self.trail[1]))
        if not branch:
            return
        page = a.get('pagina')
        if (len(self.trail) != 5 or not self.trail[2].strip() or (page != '' and not _positive(page))
                or not _positive(a.get('data-protocolo')) or not _positive(a.get('identificador'))
                or a['identificador'] != a.get('data-materia-id')):
            raise ValueError('dom_es_municipal_act_identity_missing')
        self.acts.append((branch, self.trail[2].strip(), a['identificador'],
                          int(a['data-protocolo']), int(page) if page else None))

    def handle_endtag(self, tag):
        if tag == 'li' and self.trail:
            self.trail.pop()
        if tag == 'span':
            if self.in_folder and len(self.trail) == 2 and normalized(self.trail[1]) in _BRANCHES:
                self.municipal_folders += 1
            self.in_folder = False

    def handle_data(self, data):
        if self.in_folder and self.trail:
            self.trail[-1] += data


def editions(day, evidence, deadline, fetch):
    """List regular and extra DOM editions explicitly assigned to the requested day."""
    url = _BASE + f'edicoes_from_data/{day.isoformat()}.json?subtheme=dom'
    raw, checksum = _read(url, evidence, deadline, fetch)
    result = json.loads(raw)
    if (not isinstance(result, dict) or result.get('data') != day.isoformat()
            or not isinstance(result.get('itens'), list)):
        raise ValueError('dom_es_calendar_day_unverified')
    if (result.get('erro') is True and result['itens'] == []
            and normalized(result.get('msg', '')).strip('!.') == 'edicao nao existente'):
        return
    if result.get('erro') is not False:
        raise ValueError('dom_es_calendar_day_unverified')
    for item in result['itens']:
        if (not isinstance(item, dict) or item.get('data') != day.strftime('%d/%m/%Y')
                or not _positive(item.get('id')) or not _positive(item.get('paginas'))
                or not normalized(item.get('tipo_edicao_nome', '')).startswith('dom - amunes')):
            raise ValueError('dom_es_edition_identity_unverified')
        yield str(item['id']), int(item['paginas']), {'listing_url': url, 'listing_sha256': checksum}


def witnesses(day, evidence, deadline, fetch):
    """Stream distinct original act references with their exact municipality and power."""
    for edition, pages, listing in editions(day, evidence, deadline, fetch):
        url = ORIGIN + '/portal/visualizacoes/view_html_diario/' + edition
        raw, checksum = _read(url, evidence, deadline, fetch)
        tree = _Contents()
        tree.feed(raw.decode())
        tree.close()
        if not tree.tree or not tree.municipal_folders or tree.trail:
            raise ValueError('dom_es_contents_unverified')
        for branch, city, act, protocol, page in tree.acts:
            if page is not None and page > pages:
                raise ValueError('dom_es_page_exceeds_edition')
            yield {'branch': branch, 'city': city, 'edition': edition, 'act': act, 'protocol': protocol,
                   'page': page, 'edition_pages': pages, 'edition_day': day.isoformat(), 'contents_url': url,
                   'contents_sha256': checksum, **listing}


class _Body(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_body, self.hidden, self.words = False, 0, []

    def handle_starttag(self, tag, attrs):
        if tag == 'body':
            self.in_body = True
        if tag in ('style', 'script'):
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag == 'body':
            self.in_body = False
        if tag in ('style', 'script') and self.hidden:
            self.hidden -= 1

    def handle_data(self, data):
        if self.in_body and not self.hidden:
            self.words.extend(data.split())


def original_html_text(raw):
    """Read visible text from an HTML act, excluding page furniture and scripts."""
    body = _Body()
    body.feed(raw.decode('utf-8-sig'))
    body.close()
    if len(body.words) < 12 or re.search(r'(?:not found|acesso negado|500 internal server error)',
                                         normalized(' '.join(body.words[:50]))):
        raise ValueError('dom_es_original_body_unverified')
    return ' '.join(body.words)


def original(witness, evidence, deadline, fetch):
    """Verify the protocol, page, issuer and date independently in the act metadata."""
    suffix = f"{witness['act']}/{witness['edition']}"
    meta_url = _BASE + 'publicacoes_ver_info/' + suffix + '.json'
    raw, checksum = _read(meta_url, evidence, deadline, fetch)
    info = json.loads(raw)
    if not isinstance(info, dict) or not isinstance(info.get('categoria_completa'), str):
        raise ValueError('dom_es_original_identity_unverified')
    path = [normalized(s) for s in info.get('categoria_completa', '').split('>') if s.strip()]
    page = info.get('pagina_inicial')
    if (len(path) != 4 or _BRANCHES.get(path[1]) != witness['branch']
            or path[2] != normalized(witness['city']) or info.get('protocolo') != witness['protocol']
            or type(page) is not int or not 1 <= page <= witness['edition_pages']
            or witness['page'] not in (None, page) or not info.get('titulo')
            or info.get('data') != date.fromisoformat(witness['edition_day']).strftime('%d/%m/%Y')
            or info.get('url') != ORIGIN + f"/portal/visualizacoes/html/{witness['edition']}/"
                                    f"#e:{witness['edition']}/#m:{witness['act']}"):
        raise ValueError('dom_es_original_identity_unverified')
    url = _BASE + 'publicacoes_ver_conteudo/' + suffix
    raw, body_hash = _read(url, evidence, deadline, fetch)
    if raw.startswith(b'%PDF-'):
        # The same act endpoint serves signed PDFs as well as rendered HTML.
        from rebuild.native.adapter import open_document
        with open_document(raw, deadline=deadline) as document:
            body_format = {'type': 'pdf', 'pages': document.page_count}
    else:
        original_html_text(raw)
        body_format = {'type': 'html'}
    return {**witness, 'page': page, 'root': ROOT, 'metadata_url': meta_url, 'metadata_sha256': checksum,
            'original_url': url, 'original_sha256': body_hash, 'original_title': info['titulo'], **body_format,
            'verification': 'dated_municipal_edition_and_original'}


def qualify(route, today, evidence, deadline, fetch):
    """Recheck an inventory candidate against a freshly read exact-scope original."""
    captured = date.fromisoformat(route['edition_day'])
    candidates = [captured] if 0 <= (today - captured).days <= 30 else []
    days = dict.fromkeys(candidates + [today - timedelta(days=i) for i in range(7)])
    for day in days:
        try:
            for row in witnesses(day, evidence, deadline, fetch):
                if row['branch'] == route['branch'] and normalized(row['city']) == normalized(route['city']):
                    try:
                        return ROOT, original(row, evidence, deadline, fetch)
                    except (OSError, ValueError):
                        continue
        except (OSError, ValueError):
            continue
    raise ValueError('dom_es_named_original_unavailable')
