"""Serve signed contest-scoped questions using the retained edition and local inference."""

from functools import partial
from hashlib import sha256
from http.client import HTTPException
import os
import re
from threading import BoundedSemaphore

from fastapi import APIRouter, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from rebuild.catalog.consultation_evidence import scope_digest, search
from rebuild.catalog.consultation_model import MODEL_SECONDS, cited_span, model_span
from rebuild.catalog.database import connect
from rebuild.catalog.official_reader import authorized_snapshot, reader_enabled
from rebuild.accounts import private_http, private_transport
from rebuild.accounts.router import body, response
from rebuild.accounts.store import Denied
from rebuild.listings.dossier_analysis import model_quote, verbatim_quote
from rebuild.delivery.contract import DIGEST, REV, UUID, ContractError, canonical, check, load_wire

router, iaia_router = APIRouter(), APIRouter()
_PATH = '/transfer/v1/official-question'
_QUESTION = ('str', 2, 240, r'[^\x00-\x1f\x7f\ud800-\udfff]+')
_REQUEST = {'contest': UUID, 'revision': REV, 'scope': DIGEST, 'question': _QUESTION}
_PROOF = {'sha256': DIGEST}
_ERRORS = (Denied, KeyError, ValueError, *private_http.TRANSIENT)
_MODEL_SLOT = BoundedSemaphore(1)


def _stored(query):
    with connect('iaia') as connection:
        connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        return search(connection, query)


def consult(query, stored=_stored, infer=None, *, select=None):
    """Keep extractive evidence available when local Qwen is busy or cannot cite a passage."""
    result = stored(query)
    candidates = result['citations']
    if not candidates:
        return result
    structured = 'basis' in candidates[0]
    if (select if structured else infer) is None or not _MODEL_SLOT.acquire(blocking=False):
        return result
    citations = []
    try:
        if structured:
            citations = cited_span(candidates, select(candidates, query['question']))
        else:
            text = '\n\n'.join(item['quote'] for item in candidates)
            quote = verbatim_quote(text, query['question'], infer)
            if quote:
                for item in candidates:
                    if quote in item['quote']:
                        citations = [item | {'quote': quote, 'offset': item['offset'] + item['quote'].index(quote)}]
                        break
    except (OSError, HTTPException, KeyError, IndexError, ValueError, TypeError):
        pass
    finally:
        _MODEL_SLOT.release()
    # A replacement or revocation can arrive while inference runs without a database lock.
    current = stored(query)
    return {'mode': 'qwen', 'citations': citations} if current == result and citations else current


def _serve(raw):
    transport = private_transport.Transport()
    query = private_transport.verify(_PATH, raw, _REQUEST, transport.key('official-page-request'))
    enabled = os.getenv('ENABLE_CONSULTATION_QWEN') == '1'
    payload = canonical(consult(query, infer=partial(model_quote, timeout=MODEL_SECONDS) if enabled else None,
                                select=model_span if enabled else None))
    proof = private_transport.sign(_PATH, {'sha256': sha256(payload).hexdigest()}, _PROOF,
                                   transport.key('official-page-response'), request=raw)
    return Response(payload, media_type='application/json', headers={'X-Dentro-Consultation': proof.decode(),
                                                                    'Cache-Control': 'no-store'})


@iaia_router.post(_PATH)
async def question_transfer(request: Request):
    """Answer an authenticated public-evidence query on the iaia side."""
    try:
        raw = await private_http.read_wire(request, _PATH)
        return await run_in_threadpool(_serve, raw)
    except (*_ERRORS, ClientDisconnect) as error:
        return private_http.wire_error(error)


def _remote(query):
    transport = private_transport.Transport()
    raw = private_transport.sign(_PATH, query, _REQUEST, transport.key('official-page-request'))
    with transport.peer.exchange(_PATH, raw, {'Content-Type': 'application/json'}, MODEL_SECONDS + 20) as reply:
        headers = reply.headers.get_all('X-Dentro-Consultation', [])
        if len(headers) != 1:
            raise ContractError('Missing consultation proof')
        proof = private_transport.verify(_PATH, headers[0].encode('ascii'), _PROOF,
                                         transport.key('official-page-response'), request=raw)
        size = private_transport.framed_length(reply, 'application/json', 32768)
        payload = reply.read(size)
        if len(payload) != size or sha256(payload).hexdigest() != proof['sha256']:
            raise ContractError('Incomplete consultation')
    return load_wire(payload)


@router.post('/api/catalog/consultation/{contest}')
async def question(request: Request, contest: str):
    """Answer a question using the same catalog scope as the reader and the stored public pages."""
    if not reader_enabled() or not re.fullmatch(UUID[3], contest):
        return response({'error': 'consultation_unavailable'}, 404)
    try:
        data = await body(request, public_loopback=True)
        check(data, {'question': _QUESTION})
        text = data['question'].strip()
        if len(text) < 2 or len(canonical(text)) > 1024:
            raise ValueError('Invalid question')
    except (ClientDisconnect, ValueError, OverflowError, PermissionError, TimeoutError):
        return response({'error': 'invalid_question'}, 400)
    snapshot, denied = await run_in_threadpool(authorized_snapshot, request, contest)
    if denied is not None:
        return denied
    query = {'contest': contest, 'revision': snapshot['revision'], 'scope': scope_digest(snapshot), 'question': text}
    try:
        result = await run_in_threadpool(_remote, query)
    except _ERRORS:
        return response({'error': 'consultation_unavailable'}, 503)
    if result['citations']:
        current, denied = await run_in_threadpool(authorized_snapshot, request, contest)
        if denied is not None:
            return denied
        if current['revision'] != query['revision'] or scope_digest(current) != query['scope']:
            return response({'mode': 'changed', 'citations': []})
    return response(result)
