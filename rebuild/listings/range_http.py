"""Retain bounded official HTTP evidence with a verifiable parent chain."""
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import partial
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import tempfile
import time
from urllib.parse import parse_qs, urlsplit
import zlib

from rebuild.core.urls import canonical_url
from rebuild.evidence.spool import PdfSpool, transfer_deadline
from rebuild.institutions.source import PublicHTTPS
from rebuild.core.encoding import digest
from rebuild.listings import ba_imap_protocol as imap
from rebuild.listings.range_retry_pages import RetryPages


MIB = 1024 * 1024
MAX_RESPONSE = 48 * MIB
SENADO_JOURNAL_PDF_LIMIT = 112 * MIB
CIGA_SIGNED_PDF_LIMIT = 64 * MIB
CIGA_SCOPE_REQUESTS = 160
MAX_SCOPE_BYTES = 384 * MIB
MAX_SCOPE_REQUESTS = 95
MAX_REQUEST_SECONDS = 45
TRF4_MONTH_FORM = 'https://www.trf4.jus.br/trf4/diario/edicoes_anteriores.php'
ACRE_MONTH_FORM = 'https://diario.ac.gov.br/'
RR_DIARY = 'https://imprensaoficial.rr.gov.br/'
RR_VIEW_FORM = RR_DIARY + '_visualizar-doe/'
CIGA_ENTITY_ROOT = re.compile(r'https://diariomunicipal[.]sc[.]gov[.]br/[?]r=site%2Fportal'
                              r'&codigoEntidade=[1-9][0-9]{0,11}')
TRF5_DIARY = 'https://www4.trf5.jus.br/diarioeletinternet/'
TRF5_DIARY_FORM = TRF5_DIARY + 'paginas/consultas/consultaDiario.faces'
AMM_MG_HOME = 'https://www.diariomunicipal.com.br/amm-mg/'
AMM_MG_CALENDAR = AMM_MG_HOME + 'materia/calendario'


@dataclass(frozen=True)
class Response:
    """Bounded bodies returned to one official source adapter."""

    url: str
    raw: bytes
    status: int
    headers: dict


class SourceFailure(ValueError):
    """An observed source failure that must be shown as a coverage gap."""


class AlternateAddressTimeout(SourceFailure):
    """A timed-out public request with another address advertised for the same TLS hostname."""


def _read(response, limit, deadline, *, gzip_allowed=False):
    size = response.getheader('Content-Length')
    if size is not None and (not size.isascii() or not size.isdecimal() or len(size) > 18):
        raise SourceFailure('invalid_content_length')
    if size is not None and int(size) > limit:
        raise SourceFailure('response_byte_limit')
    encoding = response.getheader('Content-Encoding')
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS) if gzip_allowed and encoding == 'gzip' else None
    if encoding not in (None, 'identity') and decoder is None:
        raise SourceFailure('unsupported_content_encoding')
    body = bytearray()
    transferred = 0
    while True:
        if time.monotonic() >= deadline:
            raise SourceFailure('response_deadline')
        block = response.read1(min(65536, limit + 1 - transferred))
        if not block:
            break
        transferred += len(block)
        try:
            body.extend(decoder.decompress(block, limit + 1 - len(body)) if decoder else block)
        except zlib.error as error:
            raise SourceFailure('invalid_gzip_response') from error
        if len(body) > limit or transferred > limit:
            raise SourceFailure('response_byte_limit')
    if (response.length not in (None, 0) or size is not None and transferred != int(size)
            or decoder is not None and (not decoder.eof or decoder.unused_data)):
        raise SourceFailure('incomplete_response')
    return bytes(body)


def issuer_contexts(path, hosts, *, selected_only=False):
    """Load reviewed missing intermediates for named hosts without adding trust anchors."""
    if not 0 < path.stat().st_size <= 16384:
        raise ValueError('Invalid issuer configuration size')
    rules = json.loads(path.read_bytes())
    if not isinstance(rules, dict) or (not selected_only and set(rules) - set(hosts)):
        raise ValueError('TLS issuers must belong to configured source hosts')
    contexts = {}
    for host, rule in rules.items():
        if host not in hosts:
            continue
        name = rule.get('file')
        if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+\.der', name):
            raise ValueError('Named issuer certificate file required')
        certificate = path.with_name(name)
        if not 0 < certificate.stat().st_size <= 8192:
            raise ValueError('Issuer certificate size outside bounds')
        raw = certificate.read_bytes()
        if digest(raw) != rule.get('sha256'):
            raise ValueError('Issuer certificate fingerprint differs from reviewed identity')
        pem = ssl.DER_cert_to_PEM_cert(raw)
        binary = shutil.which('openssl')
        if binary is None:
            raise ValueError('Existing certificate verifier required for issuer supplements')
        with tempfile.NamedTemporaryFile(suffix='.pem') as checked:
            checked.write(pem.encode())
            checked.flush()
            outcome = subprocess.run([binary, 'verify', checked.name], capture_output=True, timeout=5)
        if outcome.returncode:
            raise ValueError('Issuer certificate does not chain to the existing trust store')
        context = ssl.create_default_context()
        # The supplied certificate may complete the chain, but the normal system root must still validate it.
        context.verify_flags &= ~getattr(ssl, 'VERIFY_X509_PARTIAL_CHAIN', 0)
        context.load_verify_locations(cadata=pem)
        contexts[host] = context
    return contexts


def _one_request(url, method, body, headers, limit, deadline, *, contexts, idle_timeout=8, address_penalties=None, bounded_gzip=False):
    parsed = urlsplit(url)
    connection = PublicHTTPS(parsed.hostname, context=contexts.get(parsed.hostname), address_penalties=address_penalties,
                             timeout=min(idle_timeout, max(0.1, deadline - time.monotonic())))
    try:
        with transfer_deadline(connection, deadline) as remember:
            target = parsed.path + ('?' + parsed.query if parsed.query else '')
            connection.request(method, target, body=body, headers={
                'user-agent': 'Dentro-publicacao/1', 'accept-encoding': 'identity', 'accept': '*/*', **headers,
            })
            remember()
            response = connection.getresponse()
            result = {key.lower(): value for key, value in response.getheaders()}
            if url in (TRF5_DIARY, TRF5_DIARY_FORM):
                # Other load balancer cookies are unrelated to the publisher form.
                cookies = [value for key, value in response.getheaders()
                           if key.lower() == 'set-cookie' and value.startswith('JSESSIONID=')]
                result.pop('set-cookie', None)
                if len(cookies) == 1:
                    result['set-cookie'] = cookies[0]
            if url == AMM_MG_HOME:
                # Load balancer cookies are outside the public calendar session.
                cookies = [value for key, value in response.getheaders()
                           if key.lower() == 'set-cookie' and value.startswith('PHPSESSID=')]
                result.pop('set-cookie', None)
                if len(cookies) == 1:
                    result['set-cookie'] = cookies[0]
            gzip_allowed = method == 'GET' and not headers and (bounded_gzip or (
                (parsed.hostname in ('diariomunicipal.sc.gov.br', 'static.dom.sc.gov.br') and parsed.path == '/')
                or (parsed.hostname == 'diariooficial.to.gov.br' and parsed.path in ('/', '/busca'))))
            # A successful HEAD advertises the GET size but carries no representation body.
            raw = _read(response, limit, deadline, gzip_allowed=gzip_allowed) if response.status == 200 and method != 'HEAD' else b''
            return Response(url, raw, response.status, result)
    except SourceFailure:
        raise
    except TimeoutError as error:
        if address_penalties is not None and connection.endpoint and connection.alternative:
            key = connection.endpoint
            address_penalties[key] = address_penalties.get(key, 0) + 1
            raise AlternateAddressTimeout('transport_TimeoutError') from error
        raise SourceFailure('transport_TimeoutError') from error
    except (HTTPException, OSError, ValueError) as error:
        raise SourceFailure('transport_' + type(error).__name__) from error
    finally:
        connection.close()


def retain(directory, raw):
    """Store one immutable public body by digest using an atomic owner-only write."""
    key = digest(raw)
    _retain_chunks(directory, key, (raw,))
    return key


def retain_pdf(directory, spool, deadline):
    """Retain an already verified PDF spool without loading it into memory."""
    if not isinstance(spool, PdfSpool):
        raise ValueError('Verified public PDF spool required')
    _retain_chunks(directory, spool.content_digest, spool.chunks(deadline))


def _retain_chunks(directory, key, chunks):
    path = directory / key
    if not path.exists():
        temporary = tempfile.NamedTemporaryFile(dir=directory, prefix='.partial-', delete=False)
        try:
            with temporary:
                for chunk in chunks:
                    temporary.write(chunk)
                temporary.flush()
                os.fsync(temporary.fileno())
            os.link(temporary.name, path)
            descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        except FileExistsError:
            pass
        finally:
            Path(temporary.name).unlink()


def _ciga_signed_storage(url):
    parts = urlsplit(url)
    if (parts.netloc == 'edicao.dom.sc.gov.br' and not parts.query
            and re.fullmatch(r'/20[0-9]{2}/(?:0[1-9]|1[0-2])/[0-9]+_edicao_[0-9]+_assinada[.]pdf', parts.path)):
        return 'https://s3cache.dom.sc.gov.br/edicoes' + parts.path
    return None


def _roraima_form(parent, body):
    if type(body) is not bytes or not 1 <= len(body) <= 512:
        return False
    month = re.fullmatch(re.escape(RR_DIARY) + r'_visualizar-mes/[?]ano=(20[0-9]{2})&mes=(0[1-9]|1[0-2])', parent)
    if not month:
        return False
    try:
        fields = parse_qs(body.decode('ascii'), keep_blank_values=True, strict_parsing=True, max_num_fields=6)
    except ValueError:
        return False
    patterns = {'doe': rf'{month[1]}/{month[2]}/doe-{month[1]}{month[2]}[0-3][0-9][.]pdf',
                'ipconexao': r'[0-9.]{7,15}', 'dia': r'[0-3][0-9]', 'mes': r'[01][0-9]',
                'ano': r'20[0-9]{2}', 'hora': r'[0-2][0-9]:[0-5][0-9]:[0-5][0-9]'}
    return set(fields) == set(patterns) and all(
        len(fields[key]) == 1 and re.fullmatch(pattern, fields[key][0]) for key, pattern in patterns.items())


class OfficialFetch:
    """Constrain a date scan to one reviewed root and its configured official hosts."""

    def __init__(self, root, profile, directory, deadline, *, cache=None, network=None, contexts=None):
        self.root = canonical_url(root)
        self.ciga_reader = CIGA_ENTITY_ROOT.fullmatch(self.root) is not None
        self.ba_imap_reader = profile.get('protocol') == imap.PROTOCOL
        self.hosts = frozenset(profile['hosts'])
        self.bearer_hosts = frozenset(profile.get('bearer_hosts', []))
        self.token_paths = frozenset(profile.get('token_paths', []))
        self.directory, self.deadline = directory, deadline
        penalties = {} if profile.get('resume_public_pages') else None
        self.network = network if network is not None else partial(_one_request, contexts=contexts or {},
                                                                   address_penalties=penalties)
        self.cache = {} if cache is None else cache
        self.seen, self.receipts = set(), []
        self.acquisitions = {}
        self.transferred, self.requests = 0, 0

    def _authorization(self, url, parent, method, body, headers):
        parsed = urlsplit(url)
        if parsed.hostname not in self.hosts or (url != self.root and parent not in self.seen):
            raise SourceFailure('unverified_source_edge')
        supplied = {key.lower(): value for key, value in (headers or {}).items()}
        if self.ba_imap_reader:
            if not imap.authorized(self.root, url, parent, method, body, supplied):
                raise SourceFailure('unverified_imap_request')
            return supplied
        if supplied == {'x-requested-with': 'XMLHttpRequest'}:
            if (self.root == 'https://diariooficialms.com.br/assomasul' and parent == self.root
                    and method == 'GET' and body is None
                    and re.fullmatch(r'https://diariooficialms[.]com[.]br/\?data=[0-9]{2}/[0-9]{2}/20[0-9]{2}',
                                     url)):
                return supplied
        if set(supplied) - {'authorization', 'content-type', 'accept', 'referer'}:
            raise SourceFailure('unexpected_request_header')
        if 'referer' in supplied and canonical_url(supplied['referer']) not in self.seen:
            raise SourceFailure('unverified_request_referer')
        if 'authorization' in supplied and parsed.hostname not in self.bearer_hosts:
            raise SourceFailure('unverified_bearer_destination')
        if method == 'POST':
            if url == RR_VIEW_FORM:
                if (self.root != RR_DIARY + '_inicial/' or parent not in self.seen
                        or supplied != {'content-type': 'application/x-www-form-urlencoded'}
                        or not _roraima_form(parent, body)):
                    raise SourceFailure('unverified_roraima_edition_form')
                return supplied
            if url == ACRE_MONTH_FORM:
                if (self.root != url or parent != url or parent not in self.seen
                        or supplied != {'content-type': 'application/x-www-form-urlencoded'}
                        or type(body) is not bytes
                        or re.fullmatch(rb'mesano=(?:0[1-9]|1[0-2])%2F20[0-9]{2}', body) is None):
                    raise SourceFailure('unverified_acre_month_form')
                return supplied
            if url == TRF4_MONTH_FORM:
                if (re.fullmatch(r'https://www[.]trf4[.]jus[.]br/trf4/diario/js/js_consulta_diario[.]js\?[a-zA-Z0-9.-]{1,80}',
                                 parent or '') is None
                        or supplied != {'content-type': 'application/x-www-form-urlencoded'}
                        or type(body) is not bytes or re.fullmatch(rb'edAnteriores=20\d\d_(?:[1-9]|1[012])', body) is None):
                    raise SourceFailure('unverified_trf4_month_form')
                return supplied
            if (parsed.hostname not in self.bearer_hosts or parsed.path not in self.token_paths or parsed.query
                    or type(body) is not bytes or len(body) > 2048 or 'authorization' in supplied):
                raise SourceFailure('unverified_token_request')
        elif method != 'GET' or body is not None:
            raise SourceFailure('unverified_request_method')
        return supplied

    def _record(self, response, parent, method, *, cached=False):
        # The anonymous portal login grants a capability. The TRF4 public search returns a chart of editions.
        public = method == 'GET' or response.url in (TRF4_MONTH_FORM, ACRE_MONTH_FORM, RR_VIEW_FORM,
                                                     AMM_MG_CALENDAR, AMM_MG_CALENDAR + '/extra')
        public = public or (self.ba_imap_reader and response.url == imap.ARCHIVE)
        body = retain(self.directory, response.raw) if public and response.raw else None
        self.receipts.append({'url': response.url, 'parent': parent, 'status': response.status,
                              'method': method, 'sha256': body, 'bytes': len(response.raw), 'cached': cached,
                              'retrieved_at': datetime.now(timezone.utc).isoformat()})
        return body

    def acquired(self, url):
        """Reuse already received exact public bytes without replaying an anonymous bearer."""
        url = canonical_url(url)
        if url not in self.seen:
            return None
        saved = self.acquisitions.get(url) or self.cache.get((url, 'GET', False)) or self.cache.get((url, 'GET', True))
        if saved is None:
            return None
        blob, headers = saved
        raw = (self.directory / blob).read_bytes()
        if digest(raw) != blob:
            raise RuntimeError('Retained range evidence bytes changed')
        return Response(url, raw, 200, headers)

    def __call__(self, url, *, parent=None, method='GET', body=None, headers=None, limit=3 * MIB, timeout=None):
        """Retain public bytes from one scoped request with an optional per-hop timeout in seconds."""
        url = canonical_url(url)
        parent = canonical_url(parent) if parent else None
        supplied = self._authorization(url, parent, method, body, headers)
        maximum = MAX_RESPONSE
        ciga_storage = _ciga_signed_storage(url) if method == 'GET' and not supplied and self.ciga_reader else None
        if ciga_storage:
            maximum = CIGA_SIGNED_PDF_LIMIT
        edition = re.fullmatch(r'https://legis[.]senado[.]leg[.]br/diarios/ver/([1-9][0-9]{0,8})', parent or '')
        if (method == 'GET' and edition and url == 'https://legis.senado.leg.br/diarios/BuscaPaginasDiario?'
                f'codDiario={edition[1]}&download=true'):
            maximum = SENADO_JOURNAL_PDF_LIMIT
        if type(limit) is not int or not 1 <= limit <= maximum:
            raise SourceFailure('invalid_response_budget')
        if timeout is not None and (type(timeout) is not int or not 1 <= timeout <= MAX_REQUEST_SECONDS):
            raise SourceFailure('invalid_request_timeout')
        for _ in range(4):
            result = self._fetch(url, parent, method, body, supplied, limit, timeout)
            if result.status == 200:
                self.seen.add(url)
                return result
            if result.status not in (301, 302, 303, 307, 308) or method == 'POST' or 'authorization' in supplied:
                raise SourceFailure(f'http_{result.status}')
            if not result.headers.get('location'):
                raise SourceFailure('redirect_location_missing')
            parent, url = url, canonical_url(result.headers['location'], url)
            self.seen.add(parent)
            self._authorization(url, parent, method, body, supplied)
            if limit > MAX_RESPONSE and url != ciga_storage:
                raise SourceFailure('large_journal_pdf_redirected')
        raise SourceFailure('redirect_hop_limit')

    def _trf5_diary_exchange(self, *, phase, parent, body=None, cookie=None):
        # Keep publisher form state outside the generic request, cache and receipt paths.
        parents = {'landing': 'https://www.trf5.jus.br/', 'months': TRF5_DIARY,
                   'list': TRF5_DIARY_FORM, 'expand': TRF5_DIARY_FORM, 'edition': TRF5_DIARY_FORM}
        url = TRF5_DIARY if phase == 'landing' else TRF5_DIARY_FORM
        if (self.root != 'https://www.cnj.jus.br/poder-judiciario/tribunais/'
                         'tribunal-regional-federal-da-5a-regiao-trf5/'
                or parent != parents.get(phase) or parent not in self.seen
                or urlsplit(url).hostname not in self.hosts):
            raise SourceFailure('unverified_trf5_diary_edge')
        if phase == 'landing':
            if body is not None or cookie is not None:
                raise SourceFailure('unverified_trf5_diary_landing')
            method, headers = 'GET', {}
        else:
            if (type(body) is not bytes or not 0 < len(body) <= 8192
                    or not re.fullmatch(r'JSESSIONID=[A-Za-z0-9._-]{8,128}', cookie or '')):
                raise SourceFailure('unverified_trf5_diary_session')
            method = 'POST'
            headers = {'content-type': 'application/x-www-form-urlencoded', 'cookie': cookie}
        maximum = MAX_RESPONSE if phase == 'edition' else MIB
        now = time.monotonic()
        allowance = min(maximum, MAX_SCOPE_BYTES - self.transferred)
        if self.requests >= MAX_SCOPE_REQUESTS or allowance <= 0 or now >= self.deadline:
            raise SourceFailure('scope_budget_exhausted')
        self.requests += 1
        response = self.network(url, method, body, headers, allowance, min(self.deadline, now + 12))
        self.transferred += len(response.raw)
        if response.status != 200 or response.url != url:
            raise SourceFailure(f'trf5_diary_http_{response.status}')
        self.seen.add(url)
        return response

    def amm_mg_calendar(self, *, extra=None, body=None, cookie=None):
        """Submit the publisher calendar within its fresh anonymous session."""
        from rebuild.listings.source_amm_mg import CALENDAR_TOKEN, SESSION_COOKIE

        if self.root != AMM_MG_HOME or urlsplit(AMM_MG_HOME).hostname not in self.hosts:
            raise SourceFailure('unverified_amm_mg_calendar_root')
        url, parent, method, headers = AMM_MG_HOME, None, 'GET', {}
        if extra is not None:
            form = (rb'calendar%5Bday%5D=(?:[1-9]|[12][0-9]|3[01])&calendar%5Bmonth%5D=(?:[1-9]|1[0-2])'
                    rb'&calendar%5Byear%5D=20[0-9]{2}&calendar%5B_token%5D=([A-Za-z0-9._-]{24,512})')
            token = re.fullmatch(form, body) if type(body) is bytes else None
            if (type(extra) is not bool or AMM_MG_HOME not in self.seen
                    or not token or not CALENDAR_TOKEN.fullmatch(token[1].decode('ascii'))
                    or not SESSION_COOKIE.fullmatch(cookie or '')):
                raise SourceFailure('unverified_amm_mg_calendar_form')
            url, parent, method = AMM_MG_CALENDAR + ('/extra' if extra else ''), AMM_MG_HOME, 'POST'
            headers = {'content-type': 'application/x-www-form-urlencoded', 'cookie': cookie,
                       'x-requested-with': 'XMLHttpRequest', 'referer': AMM_MG_HOME, 'accept': 'application/json'}
        elif body is not None or cookie is not None:
            raise SourceFailure('unverified_amm_mg_calendar_landing')
        response = self._fetch(url, parent, method, body, headers, MIB, 12, session=True)
        if response.status != 200 or response.url != url:
            raise SourceFailure(f'amm_mg_calendar_http_{response.status}')
        self.seen.add(url)
        return response

    def _fetch(self, url, parent, method, body, headers, limit, timeout, *, can_retry=True, session=False):
        resumable = isinstance(self.cache, RetryPages) and not session
        cache_key = (url, method, tuple(sorted(headers.items())), parent) if resumable else (url, method, 'authorization' in headers)
        if self.ba_imap_reader:
            # The shared lookup URL returns different authorities depending on the browser origin.
            cache_key = (self.root, url, method, parent)
        replayable = resumable and method == 'GET' and not headers
        parent_digest = self.acquisitions[parent][0] if parent in self.acquisitions else None
        capture = self.cache.captures.get((url, parent)) if replayable else None
        if capture and 'replay_parent_digest' in capture and capture['replay_parent_digest'] == parent_digest:
            path = self.directory / capture['sha256']
            if path.is_file() and not path.is_symlink():
                if capture['bytes'] > limit or path.stat().st_size > limit:
                    raise SourceFailure('response_byte_limit')
                raw = path.read_bytes()
                if len(raw) != capture['bytes'] or digest(raw) != capture['sha256']:
                    raise SourceFailure('retained_retry_page_changed')
                self.receipts.append(dict(capture, cached=True))
                self.acquisitions[url] = (capture['sha256'], capture['replay_headers'])
                return Response(url, raw, 200, capture['replay_headers'])
        if not session and method == 'GET' and cache_key in self.cache:
            blob, retained_headers = self.cache[cache_key]
            path = self.directory / blob
            if path.stat().st_size > limit:
                raise SourceFailure('response_byte_limit')
            raw = path.read_bytes()
            if digest(raw) != blob:
                raise RuntimeError('Retained range evidence bytes changed')
            response = Response(url, raw, 200, retained_headers)
            self._record(response, parent, method, cached=True)
            return response
        allowance = min(limit, MAX_SCOPE_BYTES - self.transferred)
        now = time.monotonic()
        # The entity reader can need separate act and storage redirects for each original.
        request_limit = CIGA_SCOPE_REQUESTS if self.ciga_reader else MAX_SCOPE_REQUESTS
        if self.requests >= request_limit or allowance <= 0 or now >= self.deadline:
            raise SourceFailure('scope_budget_exhausted')
        options = {} if timeout is None else {'idle_timeout': timeout}
        deadline = min(self.deadline, now + (20 if timeout is None else timeout))
        self.requests += 1
        try:
            response = self.network(url, method, body, headers, allowance, deadline, **options)
        except SourceFailure as error:
            self.transferred += allowance
            self.receipts.append({'url': url, 'parent': parent, 'method': method, 'status': None,
                                  'error': str(error), 'cached': False})
            if can_retry and replayable and isinstance(error, AlternateAddressTimeout):
                return self._fetch(url, parent, method, body, headers, limit, timeout, can_retry=False)
            raise
        self.transferred += len(response.raw)
        blob = self._record(response, parent, method)
        if not session and method == 'GET' and response.status == 200 and blob:
            public_headers = {key: value for key, value in response.headers.items()
                              if key in ('content-type', 'content-length', 'content-encoding')}
            if self.ba_imap_reader and 'access-control-allow-origin' in response.headers:
                public_headers['access-control-allow-origin'] = response.headers['access-control-allow-origin']
            self.cache[cache_key] = (blob, public_headers)
            if resumable:
                self.acquisitions[url] = (blob, public_headers)
            if replayable:
                self.receipts[-1]['replay_headers'] = public_headers
                self.receipts[-1]['replay_parent_digest'] = parent_digest
        return response
