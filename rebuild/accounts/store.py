"""Keep private account operations atomic in the VPS PostgreSQL authority."""
import hashlib
import hmac
import json
import re
import secrets
import uuid

from psycopg.types.json import Jsonb

from rebuild.accounts.security import hash_password, token_digest, verify_password
from rebuild.accounts.scope_demand import remember
from rebuild.accounts.validation import command, login_name, text


class Denied(Exception):
    """An absent, expired, disabled or revoked account/session cannot authorize use."""


class Conflict(Exception):
    """The command conflicts with a committed private revision or prior request ID."""


def create_account(connection, login, password, display_name):
    """Create one operator-provisioned account without a default password or public signup."""
    login_name(login)
    text(display_name, 100, empty=False)
    encoded = hash_password(password)
    owner = uuid.uuid4()
    connection.execute('''INSERT INTO dentro_app_account(owner_id,login,password_hash,display_name)
        VALUES (%s,%s,%s,%s)''', (owner, login, encoded, display_name))
    return owner


def identity(connection, token, csrf=None):
    """Derive and lock the current owner exclusively from a live opaque session."""
    if not isinstance(token, str) or not re.fullmatch(r'[a-f0-9]{64}', token):
        raise Denied
    digest = token_digest(token)
    subject = connection.execute('SELECT owner_id FROM dentro_app_account_session WHERE token_digest=%s', (digest,)).fetchone()
    if subject is None:
        raise Denied
    # Every account/session mutation locks the account first; recheck session expiry
    # after waiting so logout-all and simultaneous rotations have one ordering.
    row = connection.execute('''SELECT owner_id,login,display_name,profile_text,preferences,revision
        FROM dentro_app_account WHERE owner_id=%s AND disabled_at IS NULL FOR UPDATE''', (subject[0],)).fetchone()
    session = connection.execute('''SELECT csrf_token,expires_at FROM dentro_app_account_session
        WHERE token_digest=%s AND owner_id=%s AND revoked_at IS NULL AND expires_at>clock_timestamp()''', (digest, subject[0])).fetchone()
    if row is None or session is None:
        raise Denied
    if csrf is not None and (not isinstance(csrf, str) or not re.fullmatch(r'[a-f0-9]{64}', csrf)
                             or not hmac.compare_digest(session[0], csrf)):
        raise Denied
    return row + session


def profile(row):
    """Return the owner-visible profile without credential or internal authorization data."""
    return {'login': row[1], 'display_name': row[2], 'profile_text': row[3],
            'preferences': row[4], 'revision': row[5]}


def _new_session(connection, owner):
    token, csrf = secrets.token_hex(32), secrets.token_hex(32)
    expiry = connection.execute('''WITH timing AS (SELECT clock_timestamp() AS now)
        INSERT INTO dentro_app_account_session(token_digest,owner_id,csrf_token,created_at,expires_at)
        SELECT %s,%s,%s,now,now+interval '12 hours' FROM timing RETURNING expires_at''',
        (token_digest(token), owner, csrf)).fetchone()[0]
    return token, csrf, expiry


def login_password(connection_factory, login, password, old_token):
    """Verify password work outside database locks, then issue a new server session."""
    login_name(login)
    with connection_factory() as connection:
        candidate = connection.execute('SELECT owner_id,password_hash FROM dentro_app_account WHERE login=%s', (login,)).fetchone()
    # Absent users still pay the same bounded hash cost and receive the same error.
    encoded = candidate[1] if candidate else 'scrypt-32768-8-3$' + '0' * 32 + '$' + '0' * 64
    accepted = verify_password(password, encoded)
    if not accepted or candidate is None:
        raise Denied
    with connection_factory() as connection:
        row = connection.execute('''SELECT owner_id,password_hash FROM dentro_app_account
            WHERE owner_id=%s AND disabled_at IS NULL FOR UPDATE''', (candidate[0],)).fetchone()
        if row is None or not hmac.compare_digest(row[1], encoded):
            raise Denied
        if isinstance(old_token, str) and re.fullmatch(r'[a-f0-9]{64}', old_token):
            connection.execute('''UPDATE dentro_app_account_session SET revoked_at=clock_timestamp()
                WHERE owner_id=%s AND token_digest=%s AND revoked_at IS NULL''', (row[0], token_digest(old_token)))
        token, csrf, expiry = _new_session(connection, row[0])
        connection.execute('''UPDATE dentro_app_account_session SET revoked_at=clock_timestamp()
            WHERE token_digest IN (SELECT token_digest FROM dentro_app_account_session
            WHERE owner_id=%s AND revoked_at IS NULL AND expires_at>clock_timestamp()
            ORDER BY created_at DESC,token_digest DESC OFFSET 5)''', (row[0],))
    return token, csrf, expiry


def rotate(connection, token, csrf):
    """Invalidate the presented session and atomically replace its token and CSRF secret."""
    row = identity(connection, token, csrf)
    connection.execute('UPDATE dentro_app_account_session SET revoked_at=clock_timestamp() WHERE token_digest=%s', (token_digest(token),))
    return _new_session(connection, row[0])


def logout(connection, token, csrf, all_sessions=False):
    """Revoke the current session or every session belonging to its authenticated owner."""
    row = identity(connection, token, csrf)
    if all_sessions:
        connection.execute('UPDATE dentro_app_account_session SET revoked_at=clock_timestamp() WHERE owner_id=%s AND revoked_at IS NULL', (row[0],))
    else:
        connection.execute('UPDATE dentro_app_account_session SET revoked_at=clock_timestamp() WHERE token_digest=%s', (token_digest(token),))


def sourced_preferences(connection, value):
    """Resolve every selected identity against imported IBGE labels and legal classifications."""
    municipal_only = {scope['level'] for scope in value['scopes']} == {'municipal'}
    for state in value['states']:
        row = connection.execute("SELECT kind FROM dentro_app_preference_geography WHERE level='uf' AND ibge_code=%s", (state['uf'],)).fetchone()
        if row is None:
            raise ValueError('Unknown sourced UF')
        if municipal_only and row[0] != 'state':
            raise ValueError('Federal District has no municipal scope')
        for city in state['cities']:
            locality = connection.execute('''SELECT kind FROM dentro_app_preference_geography
                WHERE level='locality' AND ibge_code=%s AND parent_id=%s''', (city, 'ibge:uf:' + state['uf'])).fetchone()
            if locality is None or (municipal_only and locality[0] != 'municipality'):
                raise ValueError('Unknown or inapplicable municipality')


def save_profile(connection, token, csrf, value):
    """Serialize a validated full replacement and its owner-scoped idempotency receipt."""
    command(value)
    row = identity(connection, token, csrf)
    digest = hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()
    prior = connection.execute('''SELECT request_digest,response FROM dentro_app_preference_command
        WHERE owner_id=%s AND request_id=%s''', (row[0], value['request_id'])).fetchone()
    if prior:
        if prior[0] != digest:
            raise Conflict
        return prior[1]
    if value['revision'] != row[5]:
        raise Conflict
    sourced_preferences(connection, value['preferences'])
    updated = connection.execute('''UPDATE dentro_app_account SET display_name=%s,profile_text=%s,preferences=%s,
        revision=revision+1 WHERE owner_id=%s RETURNING owner_id,login,display_name,profile_text,preferences,revision''',
        (value['display_name'], value['profile_text'], Jsonb(value['preferences']), row[0])).fetchone()
    result = profile(updated)
    remember(connection, value['preferences'])
    connection.execute('INSERT INTO dentro_app_preference_command(owner_id,request_id,request_digest,response) VALUES (%s,%s,%s,%s)',
                       (row[0], value['request_id'], digest, Jsonb(result)))
    return result
