"""Publisher-specific request rules that the official fetch consults at fixed points.

Each rule answers only the questions it has an opinion on and returns None otherwise. OfficialFetch asks
every rule, in RULES order, at the same points where it used to branch on a publisher:
- authorize_first: before the generic header checks; a dict accepts the request with those headers;
- authorize_post: for POST, after the generic header checks; a dict accepts it;
- public_post: whether a POST response is a public body that may be retained;
- response_limit: (largest permitted body, URL a large body may be redirected to);
- request_limit: the request budget for one scope;
- cache_key and public_headers: how GET responses are cached and which headers are kept.
request_options supplies the per-URL session cookie and gzip decisions to range_http._one_request.
"""
import re
from urllib.parse import parse_qs, urlsplit

from rebuild.listings import ba_imap_protocol as imap
from rebuild.transport.http import MIB, SourceFailure

SENADO_JOURNAL_PDF_LIMIT = 112 * MIB
CIGA_SIGNED_PDF_LIMIT = 64 * MIB
CIGA_SCOPE_REQUESTS = 160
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
ASSOMASUL_ROOT = 'https://diariooficialms.com.br/assomasul'


def request_options(url, method, headers, bounded_gzip):
    """(gzip_allowed, session_cookie) for one request."""
    parsed = urlsplit(url)
    # Publishers whose forms keep state in one session cookie, and hosts known to send gzip to plain GETs.
    session_cookie = ('JSESSIONID=' if url in (TRF5_DIARY, TRF5_DIARY_FORM)
                      else 'PHPSESSID=' if url == AMM_MG_HOME else None)
    gzip_allowed = method == 'GET' and not headers and (bounded_gzip or (
        (parsed.hostname in ('diariomunicipal.sc.gov.br', 'static.dom.sc.gov.br') and parsed.path == '/')
        or (parsed.hostname == 'diariooficial.to.gov.br' and parsed.path in ('/', '/busca'))))
    return gzip_allowed, session_cookie


def ciga_signed_storage(url):
    parts = urlsplit(url)
    if (parts.netloc == 'edicao.dom.sc.gov.br' and not parts.query
            and re.fullmatch(r'/20[0-9]{2}/(?:0[1-9]|1[0-2])/[0-9]+_edicao_[0-9]+_assinada[.]pdf', parts.path)):
        return 'https://s3cache.dom.sc.gov.br/edicoes' + parts.path
    return None


def roraima_form(parent, body):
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


class Rule:
    def authorize_first(self, fetch, url, parent, method, body, supplied):
        return None

    def authorize_post(self, fetch, url, parent, method, body, supplied):
        return None

    def public_post(self, fetch, url):
        return False

    def response_limit(self, fetch, url, parent, method, supplied):
        return None

    def request_limit(self, fetch):
        return None

    def cache_key(self, fetch, url, method, parent):
        return None

    def public_headers(self, fetch, response):
        return {}


class BahiaImap(Rule):
    def applies(self, fetch):
        return fetch.protocol == imap.PROTOCOL

    def authorize_first(self, fetch, url, parent, method, body, supplied):
        if not self.applies(fetch):
            return None
        if not imap.authorized(fetch.root, url, parent, method, body, supplied):
            raise SourceFailure('unverified_imap_request')
        return supplied

    def public_post(self, fetch, url):
        return self.applies(fetch) and url == imap.ARCHIVE

    def cache_key(self, fetch, url, method, parent):
        # The shared lookup URL returns different authorities depending on the browser origin.
        return (fetch.root, url, method, parent) if self.applies(fetch) else None

    def public_headers(self, fetch, response):
        if self.applies(fetch) and 'access-control-allow-origin' in response.headers:
            return {'access-control-allow-origin': response.headers['access-control-allow-origin']}
        return {}


class Assomasul(Rule):
    def authorize_first(self, fetch, url, parent, method, body, supplied):
        if (supplied == {'x-requested-with': 'XMLHttpRequest'} and fetch.root == ASSOMASUL_ROOT
                and parent == fetch.root and method == 'GET' and body is None
                and re.fullmatch(r'https://diariooficialms[.]com[.]br/\?data=[0-9]{2}/[0-9]{2}/20[0-9]{2}', url)):
            return supplied
        return None


class Roraima(Rule):
    def authorize_post(self, fetch, url, parent, method, body, supplied):
        if url != RR_VIEW_FORM:
            return None
        if (fetch.root != RR_DIARY + '_inicial/' or parent not in fetch.seen
                or supplied != {'content-type': 'application/x-www-form-urlencoded'}
                or not roraima_form(parent, body)):
            raise SourceFailure('unverified_roraima_edition_form')
        return supplied

    def public_post(self, fetch, url):
        return url == RR_VIEW_FORM


class Acre(Rule):
    def authorize_post(self, fetch, url, parent, method, body, supplied):
        if url != ACRE_MONTH_FORM:
            return None
        if (fetch.root != url or parent != url or parent not in fetch.seen
                or supplied != {'content-type': 'application/x-www-form-urlencoded'}
                or type(body) is not bytes
                or re.fullmatch(rb'mesano=(?:0[1-9]|1[0-2])%2F20[0-9]{2}', body) is None):
            raise SourceFailure('unverified_acre_month_form')
        return supplied

    def public_post(self, fetch, url):
        return url == ACRE_MONTH_FORM


class Trf4(Rule):
    def authorize_post(self, fetch, url, parent, method, body, supplied):
        if url != TRF4_MONTH_FORM:
            return None
        if (re.fullmatch(r'https://www[.]trf4[.]jus[.]br/trf4/diario/js/js_consulta_diario[.]js\?[a-zA-Z0-9.-]{1,80}',
                         parent or '') is None
                or supplied != {'content-type': 'application/x-www-form-urlencoded'}
                or type(body) is not bytes or re.fullmatch(rb'edAnteriores=20\d\d_(?:[1-9]|1[012])', body) is None):
            raise SourceFailure('unverified_trf4_month_form')
        return supplied

    def public_post(self, fetch, url):
        return url == TRF4_MONTH_FORM


class AmmMg(Rule):
    def public_post(self, fetch, url):
        return url in (AMM_MG_CALENDAR, AMM_MG_CALENDAR + '/extra')


class Ciga(Rule):
    def applies(self, fetch):
        return CIGA_ENTITY_ROOT.fullmatch(fetch.root) is not None

    def response_limit(self, fetch, url, parent, method, supplied):
        storage = ciga_signed_storage(url) if method == 'GET' and not supplied and self.applies(fetch) else None
        return (CIGA_SIGNED_PDF_LIMIT, storage) if storage else None

    def request_limit(self, fetch):
        # The entity reader can need separate act and storage redirects for each original.
        return CIGA_SCOPE_REQUESTS if self.applies(fetch) else None


class SenadoJournal(Rule):
    def response_limit(self, fetch, url, parent, method, supplied):
        edition = re.fullmatch(r'https://legis[.]senado[.]leg[.]br/diarios/ver/([1-9][0-9]{0,8})', parent or '')
        if (method == 'GET' and edition and url == 'https://legis.senado.leg.br/diarios/BuscaPaginasDiario?'
                f'codDiario={edition[1]}&download=true'):
            return SENADO_JOURNAL_PDF_LIMIT, None
        return None


RULES = (BahiaImap(), Assomasul(), Roraima(), Acre(), Trf4(), AmmMg(), Ciga(), SenadoJournal())
