"""Exchange bounded, signed discovery demand without exposing account data."""
import asyncio
import os
import urllib.request

from fastapi import APIRouter, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from rebuild.delivery.contract import ContractError

from rebuild.accounts import private_transport
from rebuild.accounts.store import Denied

PATH = '/transfer/v1/scope-demand'
_LIMIT = 16
_INT = ('int', 0, 2**53 - 1)
_QUERY = {'after': _INT}
_RESPONSE = {'rows': ('list', 0, _LIMIT, {'sequence': _INT, 'scope': ('str', 5, 64, r'[a-z0-9:-]+')})}
router = APIRouter()


def _page(raw, connect, key):
    query = private_transport.verify(PATH, raw, _QUERY, key)
    with connect() as connection:
        rows = connection.execute('''SELECT sequence,scope FROM public.dentro_app_scope_demand
              WHERE sequence>%s ORDER BY sequence LIMIT %s''', (query['after'], _LIMIT)).fetchall()
    return private_transport.sign(PATH, {'rows': [{'sequence': seq, 'scope': scope} for seq, scope in rows]},
                                  _RESPONSE, key, request=raw)


@router.post(PATH)
async def feed(request: Request):
    """Serve public scope keys only on the machine-authenticated catalog receiver."""
    if (os.getenv('ENABLE_SCOPE_ONBOARDING') != '1' or os.getenv('ENABLE_OFFICIAL_CATALOG_TRANSFER') != '1'
            or request.scope.get('raw_path') != PATH.encode() or request.scope.get('query_string')
            or request.headers.get('content-encoding', 'identity') != 'identity'):
        return Response(status_code=404)
    from rebuild.catalog.auth import credential
    from rebuild.accounts.router import connect

    raw = bytearray()
    try:
        async with asyncio.timeout(5):
            async for chunk in request.stream():
                if len(raw) + len(chunk) > 2048:
                    return Response(status_code=413)
                raw.extend(chunk)
        result = await run_in_threadpool(_page, bytes(raw), connect, credential)
    except (ContractError, Denied, ValueError):
        return Response(status_code=403)
    except TimeoutError:
        return Response(status_code=408)
    return Response(result, media_type='application/json', headers={'Cache-Control': 'no-store'})


def poll(endpoint, after, key):
    """Pull one request-bound batch from the existing private catalog peer."""
    from rebuild.catalog.publisher import NoRedirect

    if endpoint not in ('http://api:8000', 'https://api:8000'):
        raise ValueError('Unapproved scope feed endpoint')
    raw = private_transport.sign(PATH, {'after': after}, _QUERY, key)
    request = urllib.request.Request(endpoint + PATH, data=raw, method='POST',
                                     headers={'Content-Type': 'application/json'})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=5) as response:
        size = private_transport.framed_length(response, 'application/json', 2048)
        signed = response.read(size)
        if len(signed) != size:
            raise ConnectionError('Incomplete scope feed response')
    return private_transport.verify(PATH, signed, _RESPONSE, key, request=raw)['rows']
