"""Serve the bounded synthetic catalog and private authenticated transfers."""
import asyncio
from contextlib import asynccontextmanager
from functools import partial
import os
import re

import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from rebuild.catalog.auth import OFFICIAL_PATH, PATH, credential, headers, verify
from rebuild.catalog.catalog_browse import pilot_enabled, pilot_settings, preview_enabled, router as browse_router
from rebuild.catalog.database import connect
from rebuild.catalog.lifecycle_correction import read_correction_headers
from rebuild.catalog.lifecycle_preview import router as lifecycle_router
from rebuild.catalog.official_catalog_wire import validate_envelope as validate_official_envelope
from rebuild.catalog.official_receiver import receive_official
from rebuild.catalog.official_consultation import router as official_consultation_router
from rebuild.catalog.official_reader import router as official_reader_router
from rebuild.catalog.receiver import receive
from rebuild.catalog.reference_preview import router as reference_router
from rebuild.catalog.replacement_preview import router as replacement_router
from rebuild.catalog.wire import validate_envelope
from rebuild.delivery.contract import MAX_WIRE_BYTES, ContractError, canonical, load_wire
from rebuild.accounts.router import router as account_router, verify_startup
from rebuild.accounts import private_browser, private_delivery, private_maintenance, scope_feed
from rebuild.accounts.scope_demand import remember
from rebuild.accounts.store import Denied


def _official_catalog_enabled():
    return os.environ.get('ENABLE_OFFICIAL_CATALOG_TRANSFER') == '1'


@asynccontextmanager
async def lifespan(application):
    try:
        credential()
    except (OSError, ValueError):
        raise RuntimeError('Transfer credential configuration is unavailable') from None
    with connect('vps') as connection:
        connection.execute('SELECT contest_id FROM dentro_app_catalog_projection LIMIT 0')
        if _official_catalog_enabled():
            connection.execute('SELECT contest_id FROM dentro_app_official_catalog_revision LIMIT 0')
            connection.execute('SELECT offering_id FROM dentro_app_official_catalog_projection LIMIT 0')
            connection.execute('SELECT act_id FROM dentro_app_official_opening_act LIMIT 0')
        if _official_catalog_enabled() or preview_enabled():
            connection.execute('SELECT contest_id FROM dentro_app_official_lifecycle_revision LIMIT 0')
            connection.execute('SELECT contest_id FROM dentro_app_official_availability LIMIT 0')
    verify_startup()
    if pilot_enabled():
        settings, territories, _ = pilot_settings()
        if _official_catalog_enabled() and os.getenv('ENABLE_SCOPE_ONBOARDING') == '1':
            with connect('vps') as connection, connection.transaction():
                for scope in settings['scopes']:
                    remember(connection, {'scopes': [scope], 'states': territories[scope['level']]})
    if os.environ.get('ENABLE_PRIVATE_UPLOADS') == '1':
        application.state.private_uploads = runtime = private_browser.PrivateVps()
        send_command = partial(private_delivery.deliver_command, partial(connect, 'vps'), runtime.transport)
        async with private_maintenance.periodic(send_command, runtime.purge):
            yield
    else:
        yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(account_router)
app.include_router(browse_router)
app.include_router(reference_router)
app.include_router(lifecycle_router)
app.include_router(official_reader_router)
app.include_router(official_consultation_router)
app.include_router(replacement_router)
app.include_router(private_browser.router)
app.include_router(scope_feed.router)


@app.exception_handler(Denied)
async def account_denied(request, error):
    """Reject expired/revoked private reads without disclosing account existence."""
    return JSONResponse({'error': 'authentication_required'}, status_code=401,
                        headers={'Cache-Control': 'no-store', 'Vary': 'Cookie'})


@app.exception_handler(psycopg.Error)
async def database_error(request, error):
    """Keep database topology and SQL out of public error responses."""
    return JSONResponse({'error': 'catalog_unavailable'}, status_code=503)


@app.get('/api/health')
def health():
    """Check actual VPS PostgreSQL connectivity."""
    with connect('vps') as connection:
        connection.execute('SELECT 1').fetchone()
    return {'status': 'ready', 'database': 'postgresql'}


@app.get('/api/catalog')
def catalog(request: Request):
    """Read an indexed cursor page with a strict 30-default/100-maximum item limit."""
    pairs = list(request.query_params.multi_items())
    if len(pairs) != len(dict(pairs)) or set(dict(pairs)) - {'limit', 'after'}:
        return JSONResponse({'error': 'invalid_page'}, status_code=400)
    limit_text = request.query_params.get('limit', '30')
    after = request.query_params.get('after', '')
    if not re.fullmatch(r'[0-9]{1,3}', limit_text) or not 1 <= int(limit_text) <= 100 or (after and not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,95}', after)):
        return JSONResponse({'error': 'invalid_page'}, status_code=400)
    limit = int(limit_text)
    with connect('vps') as connection:
        lane = connection.execute("SELECT cursor,blocked_through FROM dentro_app_transfer_lane WHERE stream='iaia-events'").fetchone()
        if lane and lane[1] > lane[0]:
            return JSONResponse({'error': 'catalog_sync_pending'}, status_code=503)
        rows = connection.execute('''SELECT contest_id,payload,synchronized_at FROM dentro_app_catalog_projection
            WHERE state='current' AND contest_id > %s ORDER BY contest_id LIMIT %s''', (after, limit + 1)).fetchall()
    items = [{'id': row[0], 'snapshot': row[1], 'synchronized_at': row[2].isoformat(),
              'demonstration': 'SYNTHETIC · sem validade oficial'} for row in rows[:limit]]
    return {'items': items, 'next_cursor': rows[limit-1][0] if len(rows) > limit else None,
            'limit': limit, 'fixture_only': True}


def commit_delivery(message, receive_message=receive):
    with connect('vps') as connection:
        return receive_message(connection, message)


@app.post(PATH)
async def transfer(request: Request):
    """Accept the existing signed synthetic catalog transfer."""
    return await _transfer(request, PATH, validate_envelope, receive)


@app.post(OFFICIAL_PATH)
async def transfer_official(request: Request):
    """Accept signed official catalog transfers on the explicitly enabled private route."""
    if (not _official_catalog_enabled()
            or request.scope.get('raw_path') != OFFICIAL_PATH.encode('ascii')
            or request.scope.get('query_string') != b''):
        return JSONResponse({'error': 'transfer_unavailable'}, status_code=404)
    return await _transfer(request, OFFICIAL_PATH, validate_official_envelope, receive_official)


async def _transfer(request, path, validate, receive_message):
    if request.headers.get('content-encoding', 'identity') != 'identity':
        return JSONResponse({'error': 'transfer_encoding'}, status_code=415)
    length = request.headers.get('content-length')
    if length is not None and (not re.fullmatch(r'[0-9]{1,6}', length) or int(length) > MAX_WIRE_BYTES):
        return JSONResponse({'error': 'transfer_too_large'}, status_code=413)
    raw = bytearray()
    try:
        async with asyncio.timeout(5):
            async for chunk in request.stream():
                if len(chunk) > MAX_WIRE_BYTES - len(raw):
                    return JSONResponse({'error': 'transfer_too_large'}, status_code=413)
                raw.extend(chunk)
    except TimeoutError:
        return JSONResponse({'error': 'transfer_timeout'}, status_code=408)
    try:
        raw = bytes(raw)
        message = validate(load_wire(raw))
        verify(raw, request.headers, 'deliver', message, path=path)
        if path == OFFICIAL_PATH:
            correction = read_correction_headers(message, request.headers)
            if correction is not None:
                receive_message = partial(receive_message, correction=correction)
        ack = await run_in_threadpool(commit_delivery, message, receive_message)
    except ContractError:
        return JSONResponse({'error': 'transfer_rejected'}, status_code=409)
    encoded = canonical(ack)
    return Response(encoded, media_type='application/json',
                    headers=headers(encoded, 'ack', path=path, original=message))
