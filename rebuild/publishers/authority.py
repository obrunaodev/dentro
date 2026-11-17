"""Serialize exact publisher authority with current C1 and scoped C2 writers."""
from rebuild.institutions.source import canonical
import psycopg
from psycopg.pq import TransactionStatus


def lock(connection, policy, *, write=False):
    """Lock seed, directory and issuer/publisher authority in the shared writer order."""
    if (not isinstance(connection, psycopg.Connection) or connection.info.transaction_status != TransactionStatus.INTRANS
            or type(write) is not bool or type(policy) is not dict or type(policy.get('institution')) is not dict
            or type(policy.get('relationship')) is not dict):
        raise ValueError('Reviewed issuer and publisher policy required')
    issuer, publisher = policy['institution'], policy['relationship']
    fields = (issuer.get('institution_id'), issuer.get('directory_scope_key'), publisher.get('publisher_key'))
    if any(not isinstance(value, str) or not 1 <= len(value) <= 2048 for value in fields):
        raise ValueError('Bounded issuer, directory scope and publisher identities required')
    connection.execute('SELECT pg_advisory_xact_lock_shared(1313012)')
    connection.execute('SELECT pg_advisory_xact_lock_shared(1313013,hashtext(%s))', (fields[1],))
    operation = 'pg_advisory_xact_lock' if write else 'pg_advisory_xact_lock_shared'
    connection.execute('SELECT ' + operation + '(1313014,hashtext(%s))', (canonical([fields[0], fields[2]]).decode(),))
