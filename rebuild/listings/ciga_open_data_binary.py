"""Retain a self-publication's separate PDF or ZIP through its verified official storage redirect."""
from functools import partial
from io import BytesIO
from pathlib import Path
from time import monotonic
from urllib.parse import unquote, urljoin, urlsplit
from zipfile import BadZipFile, ZipFile

from rebuild.listings.ciga_open_data import DOM, verify_act
from rebuild.transport.http import MAX_RESPONSE
from rebuild.listings.range_http import _one_request
from rebuild.transport.bodies import retain


def _original_body(url, deadline, fetch):
    path = urlsplit(url).path
    decoded = unquote(path)
    if any(part in ('.', '..') for part in decoded.split('/')) or '\\' in decoded or any(ord(c) < 32 for c in decoded):
        raise ValueError('Invalid CIGA original path')
    storage = 'https://s3cache.dom.sc.gov.br' + path.removeprefix('/arquivosbd')
    chain = [url]
    for _ in range(3):
        response = fetch(chain[-1], deadline)
        if response.url != chain[-1]:
            raise ValueError('Unobserved CIGA original redirect')
        if response.status == 200:
            return response, chain
        if response.status not in (301, 302, 303, 307, 308):
            raise ValueError(f'Official CIGA original returned HTTP {response.status}')
        target = urljoin(chain[-1], response.headers.get('location', ''))
        if target not in (DOM + path, storage) or target in chain:
            raise ValueError('CIGA original left its verified publisher path')
        chain.append(target)
    raise ValueError('Unresolved CIGA original redirect chain')


def acquire_original(publisher, listing, resource, archive_raw, bodies, *, deadline, network=None):
    """Fetch a separate binary advertised by a verified row, charging each hop to the shared governor."""
    if not isinstance(bodies, Path) or deadline <= monotonic():
        raise ValueError('An evidence directory and future deadline are required')
    proof = verify_act(listing, resource, archive_raw)
    url = proof['original_url']
    if not url:
        raise ValueError('Scoped CKAN record advertises an edition; use its separately verified listing for attachments')
    request = network or partial(_one_request, contexts={})

    def fetch(target, until):
        return publisher._request(request, target, 'GET', None, {}, MAX_RESPONSE, until)

    response, chain = _original_body(url, deadline, fetch)
    if urlsplit(url).path.lower().endswith('.pdf'):
        if not response.raw.startswith(b'%PDF-') or b'%%EOF' not in response.raw[-1024:]:
            raise ValueError('Publisher response is not a complete PDF original')
        media = 'application/pdf'
    else:
        try:
            with ZipFile(BytesIO(response.raw)) as z:
                if not z.infolist():
                    raise ValueError('CIGA original ZIP contains no entries')
        except BadZipFile as error:
            raise ValueError('Publisher response is not an original ZIP') from error
        media = 'application/zip'
    return dict(act_id=proof['act_id'], url=url, chain=chain, resolved_url=response.url, media_type=media,
                byte_count=len(response.raw), document_sha256=retain(bodies, response.raw),
                source_row_sha256=proof['source_row_sha256'], resource_sha256=proof['resource_sha256'])
