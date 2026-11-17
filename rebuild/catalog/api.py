"""Serve the bounded synthetic catalog and the private authenticated transfer endpoint."""
import asyncio
from contextlib import asynccontextmanager
import re

import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from auth import credential, headers, verify
from database import connect
from receiver import receive, SequenceGap
from wire import ContractError, canonical, load_wire, validate_envelope
from rebuild.accounts.router import router as account_router, verify_startup
from rebuild.accounts.store import Denied


@asynccontextmanager
async def lifespan(application):
    try:
        credential()
    except (OSError, ValueError):
        raise RuntimeError('Transfer credential configuration is unavailable') from None
    with connect('vps') as connection:
        connection.execute('SELECT contest_id FROM dentro_app_catalog_projection LIMIT 0')
    verify_startup()
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(account_router)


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


def commit_delivery(message):
    try:
        with connect('vps') as connection:
            return receive(connection, message)
    except SequenceGap:
        # The rejected delivery rolls back; persist the observation in a separate transaction.
        with connect('vps') as connection:
            connection.execute("INSERT INTO dentro_app_transfer_lane VALUES ('iaia-events',0,%s) ON CONFLICT (stream) DO UPDATE SET blocked_through=greatest(dentro_app_transfer_lane.blocked_through,EXCLUDED.blocked_through)", (message['sequence'],))
        raise


@app.post('/transfer/v1/catalog')
async def transfer(request: Request):
    """Bound raw input, authenticate before receipt lookup, and ACK only committed work."""
    if request.headers.get('content-encoding', 'identity') != 'identity':
        return JSONResponse({'error': 'transfer_encoding'}, status_code=415)
    length = request.headers.get('content-length')
    if length is not None and (not re.fullmatch(r'[0-9]{1,6}', length) or int(length) > 65536):
        return JSONResponse({'error': 'transfer_too_large'}, status_code=413)
    raw = bytearray()
    try:
        async with asyncio.timeout(5):
            async for chunk in request.stream():
                if len(chunk) > 65536 - len(raw):
                    return JSONResponse({'error': 'transfer_too_large'}, status_code=413)
                raw.extend(chunk)
    except TimeoutError:
        return JSONResponse({'error': 'transfer_timeout'}, status_code=408)
    try:
        message = load_wire(bytes(raw))
        validate_envelope(message)
        verify(bytes(raw), request.headers, 'deliver', message)
        ack = await run_in_threadpool(commit_delivery, message)
    except ContractError:
        return JSONResponse({'error': 'transfer_rejected'}, status_code=409)
    encoded = canonical(ack)
    return Response(encoded, media_type='application/json', headers=headers(encoded, 'ack'))
