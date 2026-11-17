"""Reserve and charge exact pixel work in the existing PostgreSQL execution lease."""
from psycopg.types.json import Jsonb

from rebuild.extraction import execution
from rebuild.extraction.queue import LeaseLost

_LEASE_SECONDS = 120


def reserve(connection, key, token):
    """Coalesce exact input aliases and reserve a lease without spending a model attempt."""
    connection.execute('''INSERT INTO public.dentro_iaia_native_execution_lease
        (cache_key,state,attempts,lifetime_attempts) VALUES (%s,'available',0,0) ON CONFLICT DO NOTHING''',(key,))
    state,attempts,lifetime,retries,live=connection.execute('''SELECT state,attempts,lifetime_attempts,operator_retries,expires_at>clock_timestamp()
        FROM public.dentro_iaia_native_execution_lease WHERE cache_key=%s FOR UPDATE''',(key,)).fetchone()
    counters={'attempts':attempts,'lifetime_attempts':lifetime,'operator_retries':retries}
    if state=='leased' and live:
        return {'status':'busy',**counters}
    latest=connection.execute('''SELECT lease_token,intent_id,outcome,candidate_id FROM public.dentro_iaia_vision_dispatch_record
        WHERE physical_key=%s AND lifetime_attempt IS NOT NULL
        ORDER BY lifetime_attempt DESC LIMIT 1''',(key,)).fetchone()
    previous=({'dispatch_token':str(latest[0]),'dispatch_intent_id':latest[1],'outcome':latest[2],
               'candidate_id':latest[3]} if latest is not None else {})
    if latest is not None and latest[2]!='unknown':
        return {'status':'cached',**previous,**counters}
    if attempts>=3:
        connection.execute('''UPDATE public.dentro_iaia_native_execution_lease SET state='exhausted',
            lease_token=NULL,expires_at=NULL WHERE cache_key=%s AND state<>'exhausted' ''',(key,))
        return {'status':'exhausted',**previous,**counters}
    deferred=connection.execute('''SELECT outcome,admission,retry_at FROM public.dentro_iaia_vision_dispatch_record
        WHERE physical_key=%s AND lifetime_attempt IS NULL AND retry_at>clock_timestamp()''',(key,)).fetchone()
    if deferred is not None:
        return {'status':deferred[0],'admission':deferred[1],'retry_at':deferred[2].isoformat(),**counters}
    connection.execute('''UPDATE public.dentro_iaia_native_execution_lease SET state='leased',lease_token=%s,
        expires_at=clock_timestamp()+%s*interval '1 second' WHERE cache_key=%s''',(token,_LEASE_SECONDS,key))
    return {'status':'reserved',**counters}


def _release(connection,key,token,code=None):
    changed=connection.execute('''UPDATE public.dentro_iaia_native_execution_lease SET
        state=CASE WHEN attempts>=3 THEN 'exhausted' ELSE 'available' END,lease_token=NULL,expires_at=NULL,last_failure=%s
        WHERE cache_key=%s AND state='leased' AND lease_token=%s AND expires_at>clock_timestamp()''',
        (Jsonb({'code':code}) if code is not None else None,key,token)).rowcount
    if changed!=1:
        raise LeaseLost('Pixel dispatch lease expired or rotated')


def abandon(connection,key,token):
    """Release the original token after a stale assessment while retaining any committed charge."""
    if execution.valid(connection,key,token):
        _release(connection,key,token,'pixel_authority_changed')


def defer(connection,intent,token,status,admission,seconds):
    """Record the latest bounded pre-dispatch wait for the exact lease and start no attempt."""
    key=intent['physical_key']
    if not execution.valid(connection,key,token):
        raise LeaseLost('Pixel admission receipt arrived after lease expiry')
    row=connection.execute('''INSERT INTO public.dentro_iaia_vision_dispatch_record
        (lease_token,physical_key,intent_id,admission,outcome,retry_at)
        VALUES (%s,%s,%s,%s,%s,clock_timestamp()+%s*interval '1 second')
        ON CONFLICT (physical_key,lifetime_attempt) DO UPDATE SET lease_token=EXCLUDED.lease_token,
        intent_id=EXCLUDED.intent_id,admission=EXCLUDED.admission,outcome=EXCLUDED.outcome,retry_at=EXCLUDED.retry_at,
        created_at=clock_timestamp() RETURNING retry_at''',(token,key,intent['intent_id'],Jsonb(admission),status,seconds)).fetchone()
    _release(connection,key,token,admission['reason'])
    return row[0].isoformat()


def charge(connection,intent,token,admission):
    """Spend one attempt and record an unknown outcome in the same transaction."""
    key=intent['physical_key']
    counted=connection.execute('''UPDATE public.dentro_iaia_native_execution_lease SET
        attempts=attempts+1,lifetime_attempts=lifetime_attempts+1,
        expires_at=clock_timestamp()+%s*interval '1 second',last_failure=NULL
        WHERE cache_key=%s AND state='leased' AND lease_token=%s AND expires_at>clock_timestamp() AND attempts<3
        RETURNING attempts,lifetime_attempts,operator_retries''',(_LEASE_SECONDS,key,token)).fetchone()
    if counted is None:
        raise LeaseLost('Pixel dispatch charge requires the current unexpired lease')
    connection.execute('''INSERT INTO public.dentro_iaia_vision_dispatch_record
        (lease_token,physical_key,intent_id,lifetime_attempt,admission,outcome) VALUES (%s,%s,%s,%s,%s,'unknown')''',
        (token,key,intent['intent_id'],counted[1],Jsonb(admission)))
    return {'attempts':counted[0],'lifetime_attempts':counted[1],'operator_retries':counted[2]}


def record(connection,key,token,outcome,candidate_id):
    """Fence a bounded response and release the exact charged dispatch lease."""
    if not execution.valid(connection,key,token):
        raise LeaseLost('Pixel response arrived after lease expiry')
    changed=connection.execute('''UPDATE public.dentro_iaia_vision_dispatch_record SET
        outcome=%s,candidate_id=%s,recorded_at=clock_timestamp()
        WHERE physical_key=%s AND lease_token=%s AND lifetime_attempt IS NOT NULL AND recorded_at IS NULL''',
        (outcome,candidate_id,key,token)).rowcount
    if changed!=1:
        raise LeaseLost('Pixel response has no current charged dispatch')
    if outcome=='unknown':
        _release(connection,key,token,'pixel_outcome_unknown')
    elif not execution.complete(connection,key,token):
        raise LeaseLost('Pixel dispatch lease expired before response commit')


def grant_retry(connection,key,expected_lifetime,reason):
    """Apply the shared retry CAS to a physical key with an actual unknown dispatch at that lifetime."""
    attempted=connection.execute('''SELECT 1 FROM public.dentro_iaia_vision_dispatch_record
        WHERE physical_key=%s AND lifetime_attempt=%s AND outcome='unknown' ''',(key,expected_lifetime)).fetchone()
    if attempted is None:
        return None
    connection.execute('''UPDATE public.dentro_iaia_native_execution_lease SET state='exhausted',
        lease_token=NULL,expires_at=NULL WHERE cache_key=%s AND lifetime_attempts=%s AND attempts>=3
          AND state='leased' AND expires_at<=clock_timestamp()''',(key,expected_lifetime))
    return execution.grant_retry(connection,key,expected_lifetime,reason)
