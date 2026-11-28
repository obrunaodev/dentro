"""Serialize complete native review assignments with automatic initial reference publication."""

from psycopg.pq import TransactionStatus

from rebuild.delivery.contract import UUID, check


def lock_reference_scope(connection, contest_id):
    """Lock one contest after its source and review locks, before taking the event lane."""
    check(contest_id,UUID)
    if connection.info.transaction_status != TransactionStatus.INTRANS:
        raise ValueError('Reference scope locking requires an open transaction')
    connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,1313074))',(contest_id,))
