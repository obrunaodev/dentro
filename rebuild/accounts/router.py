"""Expose bounded same-origin browser authentication and private preferences."""
import asyncio
import json
import re
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from rebuild.accounts import store
from rebuild.accounts.security import COOKIE, settings
from rebuild.accounts.validation import CAREERS

router = APIRouter()


def connect():
    """Use the catalog's already role-pinned VPS connection without iaia credentials."""
    from rebuild.catalog.database import connect as database_connect
    return database_connect('vps')


def verify_startup():
    """Reject unsafe account deployment settings and require the private schema at startup."""
    settings()
    with connect() as connection:
        connection.execute('SELECT owner_id FROM dentro_app_account LIMIT 0')
        connection.execute('SELECT token_digest FROM dentro_app_account_session LIMIT 0')
        connection.execute('SELECT geography_id FROM dentro_app_preference_geography LIMIT 0')
        connection.execute('SELECT request_id FROM dentro_app_preference_command LIMIT 0')


def response(value, status=200):
    return JSONResponse(value, status_code=status, headers={'Cache-Control': 'no-store', 'Vary': 'Cookie'})


def reject_constant(value):
    raise ValueError('Non-JSON numeric value')


def object_pairs(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate JSON key')
    return result


async def body(request, *, public_loopback=False):
    """Read a bounded same-origin browser request; private routes require the exact configured origin."""
    policy = settings()
    origins = {policy.origin}
    if public_loopback and not policy.secure:
        configured = urlsplit(policy.origin)
        port = '' if configured.port is None else f':{configured.port}'
        origins.update(f'{configured.scheme}://{host}{port}' for host in ('localhost','127.0.0.1'))
    if (request.headers.get('origin') not in origins
            or request.headers.get('content-type', '').split(';')[0].strip() != 'application/json'
            or request.headers.get('content-encoding', 'identity') != 'identity'):
        raise PermissionError('Invalid browser origin or encoding')
    length = request.headers.get('content-length')
    if length is not None and (not re.fullmatch(r'[0-9]{1,5}', length) or int(length) > 40000):
        raise OverflowError('Body too large')
    raw = bytearray()
    async with asyncio.timeout(5):
        async for chunk in request.stream():
            if len(chunk) > 40000 - len(raw):
                raise OverflowError('Body too large')
            raw.extend(chunk)
    return json.loads(raw.decode('utf-8'), object_pairs_hook=object_pairs, parse_constant=reject_constant)


def session_response(result):
    token, csrf, expiry = result
    result = response({'csrf_token': csrf, 'expires_at': expiry.isoformat()})
    result.set_cookie(COOKIE, token, max_age=43200, httponly=True, secure=settings().secure, samesite='strict', path='/')
    return result


@router.get('/api/account')
def account(request: Request):
    """Return only the profile derived from the requesting live server session."""
    with connect() as connection:
        row = store.identity(connection, request.cookies.get(COOKIE))
    return response({**store.profile(row), 'csrf_token': row[6], 'expires_at': row[7].isoformat()})


@router.get('/api/account/options')
def options(request: Request):
    """Read sourced state/city labels and career choices for an authenticated form."""
    pairs = list(request.query_params.multi_items())
    if len(pairs) != len(dict(pairs)) or set(dict(pairs)) - {'uf'}:
        return response({'error': 'invalid_options_query'}, 400)
    uf = request.query_params.get('uf')
    if uf is not None and not re.fullmatch(r'[0-9]{2}', uf):
        return response({'error': 'invalid_options_query'}, 400)
    with connect() as connection:
        store.identity(connection, request.cookies.get(COOKIE))
        rows = connection.execute('''SELECT ibge_code,name,abbreviation,kind,source_checked_at FROM dentro_app_preference_geography
            WHERE level='uf' ORDER BY name LIMIT 100''').fetchall()
        cities = connection.execute('''SELECT ibge_code,name,kind FROM dentro_app_preference_geography
            WHERE level='locality' AND parent_id=%s ORDER BY name,ibge_code LIMIT 2000''', ('ibge:uf:' + uf,)).fetchall() if uf else []
    return response({'states': [{'id': r[0], 'name': r[1], 'abbreviation': r[2], 'kind': r[3], 'source_checked_at': r[4].isoformat()} for r in rows],
                     'cities': [{'id': r[0], 'name': r[1], 'kind': r[2]} for r in cities], 'careers': CAREERS['groups']})


def execute(operation, request, value):
    if operation == 'login':
        if type(value) is not dict or set(value) != {'login', 'password'}:
            raise ValueError('Invalid login command')
        return session_response(store.login_password(connect, value['login'], value['password'], request.cookies.get(COOKIE)))
    with connect() as connection:
        token, csrf = request.cookies.get(COOKIE), request.headers.get('x-csrf-token', '')
        if operation == 'preferences':
            return response(store.save_profile(connection, token, csrf, value))
        if value != {}:
            raise ValueError('Invalid session command')
        if operation == 'rotate':
            return session_response(store.rotate(connection, token, csrf))
        store.logout(connection, token, csrf, all_sessions=operation == 'logout-all')
    result = response({'status': 'signed_out'})
    result.delete_cookie(COOKIE, path='/', httponly=True, secure=settings().secure, samesite='strict')
    return result


async def mutate(operation, request):
    try:
        value = await body(request)
        return await run_in_threadpool(execute, operation, request, value)
    except store.Denied:
        return response({'error': 'authentication_required'}, 401)
    except store.Conflict:
        return response({'error': 'profile_conflict'}, 409)
    except PermissionError:
        return response({'error': 'browser_request_denied'}, 403)
    except OverflowError:
        return response({'error': 'request_too_large'}, 413)
    except TimeoutError:
        return response({'error': 'request_timeout'}, 408)
    except BlockingIOError:
        return response({'error': 'login_busy'}, 429)
    except (ValueError, UnicodeError, RecursionError):
        return response({'error': 'invalid_account_command'}, 400)


@router.post('/api/auth/login')
async def login(request: Request):
    """Issue a fresh server session after bounded password verification."""
    return await mutate('login', request)


@router.post('/api/auth/rotate')
async def rotate(request: Request):
    """Replace a live session atomically and reject reuse of its old token."""
    return await mutate('rotate', request)


@router.post('/api/auth/logout')
async def logout(request: Request):
    """Revoke this session and clear its browser cookie."""
    return await mutate('logout', request)


@router.post('/api/auth/logout-all')
async def logout_all(request: Request):
    """Revoke all of the authenticated owner's sessions, including a stolen copy."""
    return await mutate('logout-all', request)


@router.put('/api/account/preferences')
async def preferences(request: Request):
    """Persist a bounded owner-scoped profile replacement with a revision and request ID."""
    return await mutate('preferences', request)
