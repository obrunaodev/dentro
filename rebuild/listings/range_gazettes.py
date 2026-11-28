"""Discover dated editions from the public Jornal Minas Gerais and DOM readers."""
import base64
from datetime import date
from functools import partial
from hashlib import sha256
from html.parser import HTMLParser
import re
from urllib.parse import urlencode, urljoin, urlsplit

from rebuild.blind.protocol import caderno_matches
from rebuild.institutions.source import decode
from rebuild.core.urls import source_url
from rebuild.listings.municipal_notice_citation import opening_citation
from rebuild.listings.protocol import parse as parse_listing


MG_DAY = 'ObterEdicaoPorDataPublicacao'
MG_EDITION = 'ObterEdicaoPorId'
JSON_LIMIT = 3 * 1024 * 1024
MG_ARCHIVE_LIMIT = 24 * 1024 * 1024
MAX_PDF_SIZE = 48 * 1024 * 1024
MAX_SPLIT_PAGES = 256
CMS_SIGNED_DATA = bytes.fromhex('06092a864886f70d010702')
CMS_DATA_OCTETS = bytes.fromhex('06092a864886f70d010701a08004')


class _UnsupportedProtocol(ValueError):
    pass


class _PublicReaderUnauthorized(ValueError):
    pass


class _ScriptLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == 'script':
            self.links.extend(value for key, value in attrs if key == 'src' and value)


def _get(fetch, url, *, parent, limit, method='GET', body=None, headers=None):
    try:
        response = fetch(url, parent=parent, limit=limit, method=method, body=body, headers=headers)
    except ValueError as error:
        # The transport owns the detailed failure receipt. Never copy request headers or token bodies.
        if error.args == ('http_401',):
            raise _PublicReaderUnauthorized('Public reader returned HTTP 401') from None
        raise ValueError('Public request failed or exceeded its budget') from None
    if response.url != url:
        raise ValueError('The reader redirected outside its exact protocol URL')
    if response.status == 401:
        raise _PublicReaderUnauthorized('Public reader returned HTTP 401')
    if response.status != 200:
        raise ValueError(f'Public reader returned HTTP {response.status}')
    if not isinstance(response.raw, bytes) or not 0 < len(response.raw) <= limit:
        raise ValueError('Public reader response is empty or exceeds its byte bound')
    return response.raw


def _bundle(fetch, root, pattern, markers, *, parent=None):
    shell = _get(fetch, root, parent=parent, limit=JSON_LIMIT, headers={'Referer': parent} if parent else None)
    parser = _ScriptLinks()
    parser.feed(shell.decode('utf-8', errors='replace'))
    origin = urlsplit(root).netloc
    matches = set()
    for src in parser.links:
        target = urljoin(root, src)
        parsed = urlsplit(target)
        if parsed.scheme == 'https' and parsed.netloc == origin and re.fullmatch(pattern, parsed.path.lstrip('/')):
            matches.add(target)
    if len(matches) != 1:
        raise _UnsupportedProtocol('Official app shell has no unique reviewed reader bundle')
    script = matches.pop()
    bundle = _get(fetch, script, parent=root, limit=JSON_LIMIT)
    if any(marker not in bundle for marker in markers):
        raise _UnsupportedProtocol('The current public bundle does not advertise the reviewed API routes')
    return script


def _validate_scan(root_url, day, fetch, profile):
    if type(day) is not date or not callable(fetch) or not isinstance(profile, dict):
        raise ValueError('A calendar date, fetch boundary and protocol profile are required')
    root = source_url(root_url)
    if not isinstance(profile.get('hosts'), list) or root.hostname not in profile['hosts']:
        raise _UnsupportedProtocol('The root is outside the reviewed publisher protocol')
    return root


def _profile_path(value):
    if not isinstance(value, str) or not re.fullmatch(r'/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*/?', value):
        raise _UnsupportedProtocol('A reviewed publisher API path is required')
    return value


def _result():
    return {'editions': [], 'publications': [], 'gaps': []}


def _gap(result, url, stage, error):
    status = 'unsupported' if isinstance(error, _UnsupportedProtocol) else 'incomplete'
    result['gaps'].append({'url': url, 'stage': stage, 'reason': str(error), 'status': status})


def _mg_data(raw):
    value = decode(raw)
    if not isinstance(value, dict) or value.get('erros') != [] or 'dados' not in value:
        raise ValueError('Jornal Minas Gerais returned an invalid or failed response envelope')
    return value['dados']


def _mg_cadernos(value, day):
    if (not isinstance(value, dict) or not isinstance(value.get('dataPublicacao'), str)
            or value['dataPublicacao'] not in (day, f'{day}T00:00:00')):
        raise ValueError('Jornal Minas Gerais did not return the requested publication date')
    cadernos = value.get('cadernos')
    if not isinstance(cadernos, list) or not 1 <= len(cadernos) <= 256:
        raise ValueError('Jornal Minas Gerais did not enumerate bounded cadernos')
    result = {}
    for item in cadernos:
        if (not isinstance(item, dict) or type(item.get('id')) is not int or item['id'] <= 0
                or not isinstance(item.get('descricao'), str) or not item['descricao'].strip()
                or item['id'] in result):
            raise ValueError('Malformed or duplicate Jornal Minas Gerais caderno')
        result[item['id']] = item['descricao']
    return result


def _mg_token(fetch, script, token_url):
    token = _mg_data(_get(fetch, token_url, parent=script, method='POST', body=b'{}',
                          headers={'Content-Type': 'application/json'}, limit=16_384))
    if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9._~+/=-]{1,8192}', token):
        raise ValueError('Missing or malformed public Jornal Minas Gerais session token')
    return token


def _mg_authenticated(fetch, url, *, parent, token, token_url):
    request = source_url(url)
    if request.netloc != urlsplit(token_url).netloc or url == token_url:
        raise _UnsupportedProtocol('The anonymous token cannot be sent to this destination')
    raw = _get(fetch, url, parent=parent, limit=MG_ARCHIVE_LIMIT, headers={'Authorization': f'Bearer {token}'})
    return raw, _mg_data(raw)


def _mg_session(fetch, script, token_url):
    token = _mg_token(fetch, script, token_url)
    return partial(_mg_authenticated, fetch, token=token, token_url=token_url)


def _mg_lookup(fetch, script, day_url, token_url):
    try:
        raw = _get(fetch, day_url, parent=script, limit=MG_ARCHIVE_LIMIT)
    except _PublicReaderUnauthorized:
        # The public browser uses a publisher-issued anonymous session. Retry this exact lookup once.
        session = _mg_session(fetch, script, token_url)
        raw, value = session(day_url, parent=script)
        return raw, value, session
    return raw, _mg_data(raw), None


def _mg_archive(value, edition, expected_page):
    _mg_cadernos(value, edition['date'])
    if not caderno_matches(edition['date'], edition['id'], edition['title'], value):
        raise ValueError('Jornal Minas Gerais archive lacks the requested date and caderno identity')
    archive = value['arquivoCadernoPrincipal']
    total = archive.get('totalPaginas')
    if (type(archive.get('pagina')) is not int or archive['pagina'] != expected_page
            or type(total) is not int or total < expected_page
            or type(archive.get('arquivoUnico')) is not bool or not isinstance(archive.get('arquivo'), str)
            or not archive['arquivo']):
        raise ValueError('Jornal Minas Gerais archive has no validated pagination metadata')
    return archive


def _mg_pdf_metadata(edition, archive, raw, url):
    single = archive['arquivoUnico']
    metadata = dict(edition, pdf_url=url, pdf_encoding='mg-caderno-json-base64',
                    pdf_response_sha256=sha256(raw).hexdigest(),
                    pdf_expected_pages=archive['totalPaginas'] if single else 1,
                    pdf_page_offset=0 if single else archive['pagina'] - 1)
    _decode_mg_pdf(archive['arquivo'])
    return metadata


def _mg_parts(archive_fetch, edition, primary, total, detail_url, result):
    if total > MAX_SPLIT_PAGES:
        _gap(result, primary['pdf_url'], 'caderno_pages', ValueError('Split caderno exceeds its page bound'))
        return [primary]
    parts = [primary]
    for page in range(2, total + 1):
        url = f'{detail_url}?{urlencode({"pagina": page})}'
        try:
            raw, value = archive_fetch(url, parent=primary['pdf_url'])
            archive = _mg_archive(value, edition, page)
            if archive['arquivoUnico'] or archive['totalPaginas'] != total:
                raise ValueError('Jornal Minas Gerais split caderno page count changed')
            parts.append(dict(_mg_pdf_metadata(edition, archive, raw, url), pdf_parent=primary['pdf_url']))
        except ValueError as error:
            _gap(result, url, 'caderno_pages', error)
    return parts


def _scan_mg_archive(archive_fetch, edition, primary, detail_url, result):
    day_url = edition['listing_url']
    url = detail_url if primary is None else day_url
    try:
        if primary is None:
            if archive_fetch is None:
                raise ValueError('The public session for this caderno is unavailable')
            raw, value = archive_fetch(url, parent=day_url)
        else:
            raw, value = primary
        archive = _mg_archive(value, edition, 1)
        parent = edition['listing_parent'] if primary is not None else day_url
        metadata = dict(_mg_pdf_metadata(edition, archive, raw, url), pdf_parent=parent)
    except ValueError as error:
        _gap(result, url, 'caderno_body', error)
        return edition
    if archive['arquivoUnico']:
        return metadata
    total = archive['totalPaginas']
    if total > 1 and archive_fetch is None:
        _gap(result, url, 'caderno_pages', ValueError('The public session for remaining pages is unavailable'))
        return dict(edition, pdf_parts=[metadata])
    return dict(edition, pdf_parts=_mg_parts(archive_fetch, edition, metadata, total, detail_url, result))


def _mg_protocol(root_url, day, fetch, profile):
    root = _validate_scan(root_url, day, fetch, profile)
    reader_path = _profile_path(profile.get('reader_path')).rstrip('/') + '/'
    bearer_hosts, token_paths = profile.get('bearer_hosts'), profile.get('token_paths')
    if (not isinstance(bearer_hosts, list) or root.hostname not in bearer_hosts
            or not isinstance(token_paths, list) or len(token_paths) != 1):
        raise _UnsupportedProtocol('A reviewed same-origin public session route is required')
    token_path = _profile_path(token_paths[0])
    token_marker = '/'.join(token_path.strip('/').split('/')[-2:]).encode()
    namespace = reader_path.strip('/').split('/')[-1].encode()
    markers = (namespace + b'/' + MG_DAY.encode(), namespace + b'/' + MG_EDITION.encode(), token_marker)
    script = _bundle(fetch, root_url, r'(?:[A-Za-z0-9_-]+/)*main(?:[.-][A-Za-z0-9_-]+)?\.js', markers)
    return script, urljoin(root_url, reader_path), urljoin(root_url, token_path)


def scan_mg(root_url: str, day: date, fetch, *, profile: dict):
    """Enumerate exact-day Jornal Minas Gerais cadernos and acquire their published PDF envelopes."""
    result = _result()
    try:
        script, journal, token_url = _mg_protocol(root_url, day, fetch, profile)
    except ValueError as error:
        _gap(result, root_url, 'reader_protocol', error)
        return result
    day_url = journal + f'{MG_DAY}?{urlencode({"dataPublicacao": day.isoformat()})}'
    try:
        raw, value, archive_fetch = _mg_lookup(fetch, script, day_url, token_url)
        if value is None:
            return result
        day_text = day.isoformat()
        cadernos = _mg_cadernos(value, day_text)
    except ValueError as error:
        _gap(result, day_url, 'edition_listing', error)
        return result
    if profile.get('protocol') == 'jmg-municipal-print':
        from rebuild.listings.jmg_municipal_coverage import TITLE

        cadernos = {identity: title for identity, title in cadernos.items() if title == TITLE}
        if not cadernos:
            return result
    archive = value.get('arquivoCadernoPrincipal')
    label = archive.get('descricaoCaderno') if isinstance(archive, dict) else None
    matches = [identity for identity, title in cadernos.items() if title == label]
    primary_id = matches[0] if len(matches) == 1 else None
    if archive_fetch is None and (len(cadernos) > 1 or primary_id is None or archive.get('arquivoUnico') is not True):
        try:
            archive_fetch = _mg_session(fetch, script, token_url)
        except ValueError as error:
            _gap(result, token_url, 'public_session', error)
    for identity, title in cadernos.items():
        detail_url = journal + f'{MG_EDITION}/{identity}'
        primary = (raw, value) if identity == primary_id else None
        edition = {'id': identity, 'title': title, 'date': day_text, 'url': detail_url,
                   'listing_url': day_url, 'listing_parent': script}
        result['editions'].append(_scan_mg_archive(archive_fetch, edition, primary, detail_url, result))
    return result


def _bh_rows(raw):
    value = decode(raw)
    if (not isinstance(value, dict) or value.get('success') is not True
            or not isinstance(value.get('data'), list) or set(value) - {'success', 'data', 'message'}):
        raise ValueError('DOM did not return the complete reviewed list-response envelope')
    return value['data']


def _bh_edition(row, listing_url, api, result):
    identity = row['id']
    publication = row['dt_publicacao']
    summary_url = f'{api}/edicoes/{identity}/sumario'
    edition = {'id': identity, 'date': publication, 'url': summary_url, 'listing_url': listing_url,
               'title': f'Diário Oficial do Município de Belo Horizonte · {publication}',
               'edition_number': row.get('numero_edicao'), 'edition_type': row.get('tipo_edicao')}
    document = row.get('documento_jornal')
    try:
        edition.update(_bh_document(document, api), pdf_parent=listing_url)
    except ValueError as error:
        _gap(result, listing_url, 'edition_pdf_metadata', error)
    return edition


def _bh_document(document, api):
    if (not isinstance(document, dict) or document.get('extensao') != 'pdf'
            or document.get('mimetype') != 'application/pdf'):
        raise ValueError('DOM issue has no source-declared PDF document')
    name, prefix = document.get('nome_minio'), document.get('prefix')
    digest, size = document.get('hash_arquivo'), document.get('size')
    if (not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,239}', name)
            or (prefix not in (None, '') and (not isinstance(prefix, str) or not re.fullmatch(r'[0-9]{8}', prefix)))
            or not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{64}', digest)
            or not re.fullmatch(r'[1-9][0-9]{0,8}', str(size)) or int(size) > MAX_PDF_SIZE):
        raise ValueError('DOM issue PDF download metadata or byte count is invalid')
    query = '?' + urlencode({'prefix': prefix}) if prefix else ''
    return {'pdf_url': f'{api}/documentos/{name}{query}',
            'pdf_encoding': 'pdf', 'pdf_size': int(size), 'pdf_sha256': digest}


def _bh_summary(raw, edition, root_url, api, *, issuer=None):
    pending = list(reversed(_bh_rows(raw)))
    publications, seen = [], set()
    visited = 0
    while pending:
        node = pending.pop()
        visited += 1
        if not isinstance(node, dict) or visited > 10_000:
            raise ValueError('DOM edition summary contains invalid or unbounded entries')
        if node.get('tipo') == 'O' and isinstance(node.get('filhos'), list):
            pending.extend(reversed(node['filhos']))
            continue
        identity, title, org = node.get('id'), node.get('descricao'), node.get('orgao')
        if (node.get('tipo') != 'A' or 'filhos' in node or type(identity) is not int or identity <= 0
                or identity in seen or not isinstance(title, str) or not title.strip()
                or not isinstance(org, dict) or not isinstance(org.get('nome_orgao'), str)
                or not org['nome_orgao'].strip()):
            raise ValueError('DOM edition summary contains a malformed or duplicate act')
        seen.add(identity)
        issuer_id = _bh_issuer(org, issuer) if issuer else None
        if issuer and issuer_id is None:
            continue
        locator = {'edition_id': edition['id'], 'publication_id': str(identity), 'summary_url': edition['url']}
        publication = {'title': title, 'date': edition['date'], 'issuer': org['nome_orgao'],
                       'edition_id': edition['id'], 'publication_id': str(identity), 'kind': 'act',
                       'listing_url': edition['url'],
                       'url': urljoin(root_url, f'visualizacao/ato/{identity}'), 'locator': locator,
                       'body_url': f'{api}/edicoes/atos/{identity}/publicado'}
        if issuer_id is not None:
            publication['issuer_id'] = issuer_id
        if citation := opening_citation(title):
            publication['opening_citation'] = citation
        publications.append(publication)
    return publications


def _bh_issuer(org, issuer):
    name, sigla = issuer
    name_match, sigla_match = org['nome_orgao'] == name, org.get('sigla_orgao') == sigla
    if name_match != sigla_match:
        raise ValueError('DOM summary contains inconsistent issuer fields')
    if name_match:
        identity = org.get('id')
        if type(identity) is not int or identity <= 0:
            raise ValueError('DOM summary has no native issuer identity')
        return identity


def _bh_protocol(root_url, day, fetch, profile, *, parent=None, extra_markers=()):
    _validate_scan(root_url, day, fetch, profile)
    origin = profile.get('api_origin')
    parsed = source_url(origin)
    if (origin != f'https://{parsed.netloc}' or parsed.hostname not in profile['hosts']):
        raise _UnsupportedProtocol('A reviewed DOM API origin is required')
    api_path = _profile_path(profile.get('api_path')).rstrip('/')
    script = _bundle(fetch, root_url, r'(?:[A-Za-z0-9_-]+/)*js/app(?:[.-][A-Za-z0-9_-]+)?\.js',
                     (b'env.json', b'/v1/edicoes/buscarpublicacaopordata', b'/sumario',
                      b'/v1/documentos/', b'visualizacao/ato/', *extra_markers), parent=parent)
    env = decode(_get(fetch, urljoin(root_url, 'env.json'), parent=script, limit=65_536))
    if not isinstance(env, dict) or env.get('VUE_APP_URL_API') != origin:
        raise _UnsupportedProtocol('The DOM browser app no longer advertises the reviewed API origin')
    return script, env['VUE_APP_URL_API'] + api_path


def _bh_day(fetch, root_url, script, template, day):
    listing_url = template.format(date=day.isoformat())
    raw = _get(fetch, listing_url, parent=script, limit=JSON_LIMIT, headers={'Referer': root_url})
    _bh_rows(raw)
    inputs = {'adapter': 'date-json-v1', 'revision': 1, 'pages': [listing_url], 'date_template': template}
    rows, _ = parse_listing(raw, inputs, 0)
    return rows


def scan_bh(root_url: str, day: date, fetch, *, profile: dict):
    """Enumerate every exact-day municipal edition and its official act summary."""
    result = _result()
    try:
        script, api = _bh_protocol(root_url, day, fetch, profile)
    except ValueError as error:
        _gap(result, root_url, 'reader_protocol', error)
        return result
    template = f'{api}/edicoes/buscarpublicacaopordata?data={{date}}'
    listing_url = template.format(date=day.isoformat())
    try:
        rows = _bh_day(fetch, root_url, script, template, day)
    except ValueError as error:
        _gap(result, listing_url, 'edition_listing', error)
        return result
    for _, row in rows:
        edition = _bh_edition(row, listing_url, api, result)
        result['editions'].append(edition)
        try:
            raw = _get(fetch, edition['url'], parent=listing_url, limit=JSON_LIMIT, headers={'Referer': root_url})
            result['publications'].extend(_bh_summary(raw, edition, root_url, api))
        except ValueError as error:
            _gap(result, edition['url'], 'edition_summary', error)
    return result


def _decode_mg_pdf(encoded):
    signed = base64.b64decode(encoded, validate=True)
    if signed.startswith(b'%PDF-'):
        if b'%%EOF' not in signed[-1024:]:
            raise ValueError('Jornal Minas Gerais archive has incomplete PDF bytes')
        return signed
    # The CMS SignedData wrapper also appends signer metadata. Its encapsulated OCTET STRING defines the PDF bytes.
    outer = signed.find(CMS_SIGNED_DATA, 0, 1024)
    inner = signed.find(CMS_DATA_OCTETS, outer + len(CMS_SIGNED_DATA), 1024) if outer >= 0 else -1
    if inner < 0:
        raise ValueError('Jornal Minas Gerais archive lacks a recognized encapsulated PDF')
    length_at = inner + len(CMS_DATA_OCTETS)
    if length_at >= len(signed):
        raise ValueError('Jornal Minas Gerais archive omits the encapsulated PDF length')
    first = signed[length_at]
    if first < 0x80:
        size, start = first, length_at + 1
    elif 0x81 <= first <= 0x84:
        start = length_at + 1 + (first & 0x7F)
        size = int.from_bytes(signed[length_at + 1:start], 'big')
    else:
        raise ValueError('Jornal Minas Gerais archive has an unsupported encapsulated PDF length')
    end = start + size
    if end > len(signed) or not signed.startswith(b'%PDF-', start) or b'%%EOF' not in signed[max(start, end - 1024):end]:
        raise ValueError('Jornal Minas Gerais archive has incomplete encapsulated PDF bytes')
    return signed[start:end]


def pdf_from_edition(raw: bytes, edition: dict) -> bytes:
    """Verify and unpack a retained gazette PDF or one advertised PDF page."""
    if not isinstance(raw, bytes) or not isinstance(edition, dict):
        raise ValueError('Gazette response bytes and edition metadata are required')
    encoding = edition.get('pdf_encoding')
    if encoding == 'mg-caderno-json-base64':
        if sha256(raw).hexdigest() != edition['pdf_response_sha256']:
            raise ValueError('Jornal Minas Gerais response SHA-256 differs from retained edition metadata')
        archive = _mg_archive(_mg_data(raw), edition, edition['pdf_page_offset'] + 1)
        pages = archive['totalPaginas'] if archive['arquivoUnico'] else 1
        if pages != edition['pdf_expected_pages']:
            raise ValueError('Jornal Minas Gerais archive page count differs from retained edition metadata')
        return _decode_mg_pdf(archive['arquivo'])
    if encoding == 'pdf':
        if not raw.startswith(b'%PDF-') or len(raw) != edition['pdf_size'] or sha256(raw).hexdigest() != edition['pdf_sha256']:
            raise ValueError('DOM issue PDF fails its declared header, byte count or SHA-256')
        return raw
    raise ValueError('Unsupported gazette PDF encoding')
