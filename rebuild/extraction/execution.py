"""Coalesce in-flight public extraction by global cache identity without holding SQL locks."""
from psycopg.types.json import Jsonb


def acquire(connection, key, token, seconds):
    """Claim global CPU work or report cached/busy/exhausted without burning an intent attempt."""
    if connection.execute('SELECT 1 FROM public.dentro_iaia_native_candidate WHERE cache_key=%s',(key,)).fetchone():
        return 'cached',None
    row = connection.execute('''SELECT state,attempts,expires_at>clock_timestamp() FROM public.dentro_iaia_native_execution_lease
        WHERE cache_key=%s FOR UPDATE''',(key,)).fetchone()
    if row and row[0]=='leased' and row[2]:
        return 'busy',None
    if row and row[1]>=3:
        connection.execute('''UPDATE public.dentro_iaia_native_execution_lease SET state='exhausted',lease_token=NULL,expires_at=NULL,
            last_failure=%s WHERE cache_key=%s''',(Jsonb({'code':'global_attempts_exhausted','next_step':'operator_re_enroll'}),key))
        return 'exhausted',None
    claimed = connection.execute('''INSERT INTO public.dentro_iaia_native_execution_lease
        (cache_key,state,lease_token,expires_at,attempts,lifetime_attempts)
        VALUES (%s,'leased',%s,clock_timestamp()+%s*interval '1 second',1,1)
        ON CONFLICT(cache_key) DO UPDATE SET state='leased',lease_token=EXCLUDED.lease_token,expires_at=EXCLUDED.expires_at,
        attempts=dentro_iaia_native_execution_lease.attempts+1,lifetime_attempts=dentro_iaia_native_execution_lease.lifetime_attempts+1
        WHERE dentro_iaia_native_execution_lease.attempts<3
          AND (dentro_iaia_native_execution_lease.state<>'leased' OR dentro_iaia_native_execution_lease.expires_at<=clock_timestamp())
        RETURNING expires_at''',(key,token,seconds)).fetchone()
    if claimed is None:
        # A first-insert race may have observed no row before another claimant
        # committed. Never replace that new live token through the upsert path.
        current = connection.execute('SELECT attempts FROM public.dentro_iaia_native_execution_lease WHERE cache_key=%s',(key,)).fetchone()
        return ('exhausted' if current[0]>=3 else 'busy'),None
    return 'leased',claimed[0]


def valid(connection, key, token):
    """Require the same unexpired global execution token for a newly produced candidate."""
    row = connection.execute('''SELECT state,lease_token,expires_at>clock_timestamp()
        FROM public.dentro_iaia_native_execution_lease WHERE cache_key=%s FOR UPDATE''',(key,)).fetchone()
    return row==('leased',token,True)


def complete(connection, key, token):
    """Release the global lease in the same transaction as the immutable accepted cache row."""
    return connection.execute('''UPDATE public.dentro_iaia_native_execution_lease SET state='complete',lease_token=NULL,expires_at=NULL
        WHERE cache_key=%s AND state='leased' AND lease_token=%s AND expires_at>clock_timestamp()''',
        (key,token)).rowcount==1


def fail(connection, key, token, failure):
    """Release only this worker's global token, retaining its global attempt history."""
    connection.execute('''UPDATE public.dentro_iaia_native_execution_lease SET state=CASE WHEN attempts>=3 THEN 'exhausted' ELSE 'available' END,
        lease_token=NULL,expires_at=NULL,last_failure=%s WHERE cache_key=%s AND lease_token=%s''',
        (Jsonb(failure),key,token))


def grant_retry(connection,key,expected_lifetime,reason):
    """Reset one exhausted execution budget only at the operator's observed lifetime count."""
    return connection.execute('''UPDATE public.dentro_iaia_native_execution_lease SET state='available',attempts=0,
        lease_token=NULL,expires_at=NULL,operator_retries=operator_retries+1,last_retry_reason=%s
        WHERE cache_key=%s AND lifetime_attempts=%s AND state='exhausted'
        RETURNING lifetime_attempts,operator_retries''',(reason,key,expected_lifetime)).fetchone()
