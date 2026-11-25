"""Constrain the public IMAP reader to its advertised Bahia tenant forms."""

from datetime import date
import json
import re
from urllib.parse import urlsplit


PROTOCOL = 'ba-imap-daily'
API = 'https://diof.io.org.br/api/'
INFO = API + 'dados-cliente/info/'
ARCHIVE = API + 'diario-oficial/edicoes-anteriores-group'
ORIGINALS = API + 'diario-oficial/download/'
SAI = 'https://sai.io.org.br/Handler.ashx'
TENANTS = 'diario.io.org.br'
_GAZETTE = re.compile(r'https://([a-z0-9.-]+[.]ba[.](?:gov|leg)[.]br)/(?:homepage/?|edicoes-anteriores/?)?')
_NUMERIC = re.compile(r'https://' + re.escape(TENANTS) + r'/([1-9][0-9]{0,6})/?')


def tenant(root):
    """Return the browser origin and optional client number from a supported diary URL."""
    if match := _GAZETTE.fullmatch(root):
        return f'https://{match[1]}', ''
    if match := _NUMERIC.fullmatch(root):
        return f'https://{TENANTS}', match[1]
    raise ValueError('imap_unsupported_tenant_url')


def request_body(client, day):
    """Encode the first public archive page restricted to one tenant and date."""
    if not valid_client(client) or type(day) is not date:
        raise ValueError('imap_invalid_archive_parameters')
    stamp = day.isoformat()
    return json.dumps({'cod_cliente': client, 'dat_envio_ini': stamp, 'dat_envio_fim': stamp,
                       'edicao': None, 'des_observacao': '', 'page': 1, 'itemsPerPage': 100},
                      separators=(',', ':')).encode()


def valid_client(client):
    """Recognize the bounded integer client identifier returned by IMAP."""
    return type(client) is int and 1 <= client <= 9_999_999


def authorized(root, url, parent, method, body, headers):
    """Allow just the public tenant lookup and exact-day form with their required Origin."""
    origin, number = tenant(root)
    if method == 'GET' and body is None:
        if (url, parent, headers) in ((root, None, {}), (INFO + number, root, {'origin': origin})):
            return True
        return parent == ARCHIVE and not headers and any(re.fullmatch(pattern, url) for pattern in (
            re.escape(ORIGINALS) + r'[0-9]{4}_[0-9]{2}_[0-9]{8,16}',
            re.escape(SAI) + r'\?f=diario&query=[1-9][0-9]{0,6}&c=[1-9][0-9]{0,6}&m=0',
        ))
    if ((url, parent, method, headers) != (ARCHIVE, INFO + number, 'POST',
            {'origin': origin, 'content-type': 'application/json'}) or type(body) is not bytes or len(body) > 256):
        return False
    try:
        fields = json.loads(body)
        client = fields['cod_cliente']
        day = date.fromisoformat(fields['dat_envio_ini'])
        return (not number or str(client) == number) and body == request_body(client, day)
    except (KeyError, TypeError, ValueError):
        return False


def hosts(root):
    """Limit a gazette scan to the issuer's front end and the public IMAP file services."""
    origin, _ = tenant(root)
    return [urlsplit(origin).hostname, 'diof.io.org.br', 'sai.io.org.br']
