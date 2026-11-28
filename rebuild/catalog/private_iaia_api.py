"""Serve the iaia half of the isolated private upload runtime."""
import asyncio
from contextlib import asynccontextmanager
from functools import partial

from rebuild.catalog.database import connect
from rebuild.catalog.official_consultation import iaia_router as official_consultation_router
from rebuild.catalog.official_reader import iaia_router as official_reader_router
from fastapi import FastAPI, Request
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
from rebuild.delivery.contract import ContractError

from rebuild.accounts import private_delivery, private_gateway, private_http, private_maintenance
from rebuild.accounts import private_transport, private_worker, stage_attestation
from rebuild.accounts.store import Denied

_ERRORS = (ContractError, Denied, ClientDisconnect, *private_http.TRANSIENT)
_connect = partial(connect, 'iaia')


@asynccontextmanager
async def lifespan(application):
    transport = private_transport.Transport()
    application.state.gateway = gateway = private_gateway.Gateway(_connect, transport)
    application.state.upload_slots = asyncio.Semaphore(2)
    with _connect() as connection:
        connection.execute('SELECT purged_at FROM dentro_iaia_upload_stage LIMIT 0')
        connection.execute('SELECT text_content FROM dentro_iaia_private_document_page LIMIT 0')
    cursor = 0

    def process():
        nonlocal cursor
        cursor = private_worker.process_next(gateway, after=cursor)

    async with private_maintenance.periodic(process, partial(private_delivery.deliver_event, _connect, transport)):
        yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(official_reader_router)
app.include_router(official_consultation_router)


@app.post(private_gateway.UPLOAD_PATH)
async def upload(request: Request):
    """Validate the signed exact PDF metadata before reading the byte body."""
    path = private_gateway.UPLOAD_PATH
    gateway = request.app.state.gateway
    try:
        header = request.headers.getlist('x-dentro-private-request')
        if not private_http.matches(request, path) or len(header) != 1 or not header[0].isascii():
            raise Denied
        raw = header[0].encode('ascii')
        data = private_transport.verify(path, raw, private_gateway.UPLOAD_REQUEST, gateway.transport.key('vps-gateway'))
        async with request.app.state.upload_slots:
            await run_in_threadpool(gateway.admit_upload, data)
            with await private_http.spool_request(request, data['byte_count'], data['sha256']) as file:
                return private_http.wire_response(await run_in_threadpool(gateway.upload, raw, data, file))
    except _ERRORS as error:
        return private_http.wire_error(error)


@app.post(private_gateway.DOWNLOAD_PATH)
@app.post(private_gateway.PURGE_PATH)
async def object_operation(request: Request):
    """Use the exact private generation only after validating the authenticated VPS request."""
    gateway = request.app.state.gateway
    transport, path = gateway.transport, request.url.path
    try:
        raw = await private_http.read_wire(request, path)
        data = private_transport.verify(path, raw, private_gateway.OBJECT_REQUEST, transport.key('vps-gateway'))
        if path == private_gateway.DOWNLOAD_PATH:
            async with request.app.state.upload_slots:
                private_transport.verify(path, raw, private_gateway.OBJECT_REQUEST, transport.key('vps-gateway'))
                file = await run_in_threadpool(gateway.download, data)
            return private_http.pdf_response(file, data['byte_count'])
        await run_in_threadpool(gateway.purge, data)
        return private_http.wire_response(private_transport.sign(path, {'status': 'purged'}, private_gateway.PURGE_RESULT,
                                                                 transport.key('iaia-reply'), request=raw))
    except _ERRORS as error:
        return private_http.wire_error(error)


@app.post(private_delivery.COMMAND_PATH)
@app.post(stage_attestation.PATH)
async def control(request: Request):
    """Receive an ordered private ingest or prove committed quarantine metadata."""
    transport, path = request.app.state.gateway.transport, request.url.path
    try:
        raw = await private_http.read_wire(request, path)
        if path == private_delivery.COMMAND_PATH:
            signed = await run_in_threadpool(private_delivery.receive_command, _connect, transport, raw)
        else:
            signed = await run_in_threadpool(stage_attestation.iaia_attest, 'POST', path, raw, _connect,
                                            transport.key('proof-challenge'), transport.key('proof-decision'))
        return private_http.wire_response(signed)
    except _ERRORS as error:
        return private_http.wire_error(error)
