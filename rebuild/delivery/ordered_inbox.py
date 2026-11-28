"""Commit an ordered receipt, domain effect and cursor in one transaction."""
import uuid
from psycopg import sql
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb
from rebuild.delivery.contract import ContractError, digest


class SequenceGap(ContractError):
    """Carry a nondestructive observed missing-range watermark to the boundary."""


_TABLES = {
    'iaia-events': (sql.Identifier('public', 'dentro_app_transfer_lane'),
                    sql.Identifier('public', 'dentro_app_transfer_inbox')),
    'vps-commands': (sql.Identifier('public', 'dentro_iaia_command_lane'),
                     sql.Identifier('public', 'dentro_iaia_command_inbox')),
}


def commit_in_order(connection, message, apply_effect, *, revalidate=None, fail_before_commit=False):
    """Own the commit of an authenticated transfer or its durable gap observation."""
    if connection.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError('Event delivery requires an idle connection')
    return _commit_attempt(connection, message, apply_effect, revalidate, fail_before_commit)


def _commit_attempt(connection, message, apply_effect, revalidate, fail_before_commit):
    stream = message['stream']
    lane, inbox = _TABLES[stream]
    fingerprint = digest(message)
    with connection.transaction():
        connection.execute(sql.SQL('INSERT INTO {} (stream,cursor) VALUES (%s,0) ON CONFLICT DO NOTHING').format(lane),
                           (stream,))
        cursor, = connection.execute(sql.SQL('SELECT cursor FROM {} WHERE stream=%s FOR UPDATE').format(lane),
                                     (stream,)).fetchone()
        if revalidate is not None:
            revalidate()
        prior = connection.execute(sql.SQL('SELECT envelope_digest,ack FROM {} WHERE message_id=%s').format(inbox),
                                   (message['message_id'],)).fetchone()
        if prior:
            if prior[0] != fingerprint:
                raise ContractError('Conflicting message identity')
            return prior[1]
        if message['sequence'] > cursor + 1:
            gap = SequenceGap('Transfer sequence gap')
        elif message['sequence'] <= cursor:
            raise ContractError('Transfer sequence conflict')
        else:
            try:
                # A domain gap rolls back its effect while retaining the lane lock.
                with connection.transaction():
                    disposition = apply_effect(connection, message)
            except SequenceGap as error:
                gap = error
            else:
                ack = _record_ack(connection, message, fingerprint, disposition, lane, inbox)
                if fail_before_commit:
                    raise RuntimeError('Injected precommit failure')
                return ack
        connection.execute(sql.SQL('UPDATE {} SET blocked_through=greatest(blocked_through,%s) WHERE stream=%s')
                           .format(lane), (message['sequence'], stream))
    # The connection must have committed the hold before the caller receives rejection.
    raise gap


def _record_ack(connection, message, fingerprint, disposition, lane, inbox):
    ack = {'schema_version': message['schema_version'], 'receipt_id': str(uuid.uuid4()),
           'message_id': message['message_id'], 'receiver': message['audience'],
           'stream': message['stream'], 'sequence': message['sequence'],
           'envelope_digest': fingerprint, 'durable_commit_id': str(uuid.uuid4()),
           'disposition': disposition}
    connection.execute(sql.SQL('INSERT INTO {} (sequence,message_id,envelope_digest,ack) VALUES (%s,%s,%s,%s)')
                       .format(inbox),
                       (message['sequence'], message['message_id'], fingerprint, Jsonb(ack)))
    connection.execute(sql.SQL('UPDATE {} SET cursor=%s WHERE stream=%s').format(lane),
                       (message['sequence'], message['stream']))
    return ack
