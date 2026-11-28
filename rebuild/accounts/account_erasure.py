"""Fence access and record the canonical local intent for account erasure."""

from dataclasses import dataclass
from datetime import datetime
import re
from uuid import UUID, uuid4

from rebuild.accounts.store import Conflict, Denied, identity
from rebuild.accounts.work_quota import MAX_REVISION


@dataclass(frozen=True)
class AccountErasureIntent:
    """Minimal reconciliation marker for a fenced account awaiting erasure."""

    owner_id: UUID
    request_id: UUID
    command_id: UUID
    authorization_revision: int
    deletion_revision: int
    requested_at: datetime


def _require_uuid4(value):
    if type(value) is not UUID or value.version != 4:
        raise ValueError('Erasure requires a UUIDv4 identity')


def request_account_erasure(connection, token, csrf, request_id):
    """Atomically block a live owner and store their single pending erasure intent."""
    _require_uuid4(request_id)
    if not isinstance(csrf, str) or not re.fullmatch(r'[a-f0-9]{64}', csrf):
        raise Denied
    with connection.transaction():
        owner_id = identity(connection, token, csrf)[0]
        row = connection.execute('''UPDATE public.dentro_app_account
            SET disabled_at=clock_timestamp(), authorization_revision=authorization_revision+1
            WHERE owner_id=%s AND disabled_at IS NULL AND authorization_revision<%s
            RETURNING authorization_revision,disabled_at''', (owner_id, MAX_REVISION)).fetchone()
        if row is None:
            raise Conflict('The account authorization revision is exhausted')
        revision, requested_at = row
        connection.execute('''UPDATE public.dentro_app_account_session SET revoked_at=%s
            WHERE owner_id=%s AND revoked_at IS NULL''', (requested_at, owner_id))
        # The marker must survive eventual deletion of the account and private rows.
        intent = AccountErasureIntent(owner_id, request_id, uuid4(), revision, 1, requested_at)
        connection.execute('''INSERT INTO public.dentro_app_account_erasure_intent
            (owner_id,request_id,command_id,authorization_revision,deletion_revision,requested_at)
            VALUES (%s,%s,%s,%s,%s,%s)''', (intent.owner_id, intent.request_id, intent.command_id,
                intent.authorization_revision, intent.deletion_revision, intent.requested_at))
    return intent


def read_account_erasure(connection, owner_id, request_id):
    """Return an exact pending erasure intent for internal replay after session revocation."""
    _require_uuid4(owner_id)
    _require_uuid4(request_id)
    row = connection.execute('''SELECT owner_id,request_id,command_id,authorization_revision,
        deletion_revision,requested_at FROM public.dentro_app_account_erasure_intent
        WHERE owner_id=%s AND request_id=%s''', (owner_id, request_id)).fetchone()
    return AccountErasureIntent(*row) if row is not None else None
