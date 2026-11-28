"""Run the public archive independently of intake, private uploads and GPU workers."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import psycopg

from rebuild.catalog.lifecycle_preview import router as lifecycle
from rebuild.catalog.official_consultation import iaia_router as questions_peer, router as questions
from rebuild.catalog.official_reader import iaia_router as documents_peer, router as documents
from rebuild.accounts.store import Denied


browser = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
browser.include_router(lifecycle)
browser.include_router(documents)
browser.include_router(questions)

iaia = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
iaia.include_router(documents_peer)
iaia.include_router(questions_peer)


@browser.exception_handler(Denied)
async def unavailable_scope(request: Request, error: Denied):
    """Keep access failures private when the archive runs as an independent reader."""
    return JSONResponse({'error': 'authentication_required'}, status_code=401,
                        headers={'Cache-Control': 'no-store', 'Vary': 'Cookie'})


@browser.exception_handler(psycopg.Error)
@iaia.exception_handler(psycopg.Error)
async def unavailable_database(request: Request, error: psycopg.Error):
    """Hide database details during interruptions on either side of the transfer."""
    return JSONResponse({'error': 'archive_unavailable'}, status_code=503, headers={'Cache-Control': 'no-store'})
