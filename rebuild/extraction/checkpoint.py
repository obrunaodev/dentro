"""Commit immutable page candidates, policy decisions and lease checkpoints together."""
from psycopg.types.json import Jsonb
import uuid

from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import boundary
from rebuild.extraction.queue import LeaseLost, _authorize, _context, _identity
from rebuild.extraction.validation import cache_key, decide
from rebuild.extraction import execution


def _candidate(connection, context, page, key, identity, encoded):
    inserted = connection.execute('''INSERT INTO public.dentro_iaia_native_candidate
        (cache_key,candidate_id,content_digest,page,region,method_name,method_version,configuration_digest,candidate)
        VALUES (%s,%s,%s,%s,'full-page',%s,%s,%s,%s::jsonb) ON CONFLICT DO NOTHING''',
        (key,identity,context['content_digest'],page,context['method_name'],context['method_version'],context['configuration_digest'],encoded)).rowcount
    row = connection.execute('SELECT candidate_id FROM public.dentro_iaia_native_candidate WHERE cache_key=%s', (key,)).fetchone()
    if row!=(identity,):
        raise ValueError('Immutable native cache conflicts with this result')
    return identity,inserted


def _decision(connection, candidate_id, policy, decision):
    identity = digest(canonical([candidate_id,policy]))
    inserted = connection.execute('''INSERT INTO public.dentro_iaia_native_decision(decision_id,candidate_id,policy_revision,decision)
        VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING''', (identity,candidate_id,policy,Jsonb(decision))).rowcount
    row = connection.execute('SELECT candidate_id,policy_revision,decision FROM public.dentro_iaia_native_decision WHERE decision_id=%s', (identity,)).fetchone()
    if row!=(candidate_id,policy,decision):
        raise ValueError('Immutable native policy decision conflicts')
    return identity,inserted


def commit_page(connection, claim, candidate):
    """Fence authority/token/expiry and commit evidence, decision and completion atomically."""
    boundary(connection)
    if type(claim) is not dict or not {'run_id','page','token'}.issubset(claim):
        raise ValueError('Native lease claim required')
    if type(claim['page']) is not int or not 1<=claim['page']<=2000 or not isinstance(claim['token'],uuid.UUID):
        raise ValueError('Canonical page lease token required')
    _identity(claim['run_id'])
    with connection.transaction():
        prepared_context = _context(connection,claim['run_id'])
    decision = decide(candidate,prepared_context,claim['page'])
    encoded = canonical(candidate)
    encoded_text = encoded.decode('utf-8')
    candidate_id = digest(encoded)
    key = cache_key(prepared_context['content_digest'],claim['page'],prepared_context['method_name'],
                    prepared_context['method_version'],prepared_context['configuration_digest'])
    with connection.transaction():
        context = _context(connection,claim['run_id'])
        if context!=prepared_context:
            raise ValueError('Native run context changed during candidate validation')
        _authorize(connection,context)
        lease = connection.execute('''SELECT state,lease_token,expires_at>clock_timestamp()
            FROM public.dentro_iaia_native_page_work WHERE run_id=%s AND page=%s FOR UPDATE''', (claim['run_id'],claim['page'])).fetchone()
        if lease!=('leased',claim['token'],True):
            raise LeaseLost('Native page lease expired, rotated or completed')
        cached = connection.execute('SELECT candidate_id FROM public.dentro_iaia_native_candidate WHERE cache_key=%s',(key,)).fetchone()
        if cached is not None and cached!=(candidate_id,):
            raise ValueError('Existing canonical cache differs from supplied candidate')
        needs_execution = cached is None
        if needs_execution and not execution.valid(connection,key,claim['token']):
            raise LeaseLost('Global native execution lease expired or rotated')
        candidate_id,new_candidate = _candidate(connection,context,claim['page'],key,candidate_id,encoded_text)
        decision_id,new_decision = _decision(connection,candidate_id,context['policy_revision'],decision)
        # Recheck wall-clock expiry after evidence writes; a late result rolls all
        # three effects back, even if it passed the earlier locked-row check.
        changed = connection.execute('''UPDATE public.dentro_iaia_native_page_work SET state='done',decision_id=%s,
            lease_token=NULL,expires_at=NULL,completed_at=clock_timestamp()
            WHERE run_id=%s AND page=%s AND state='leased' AND lease_token=%s AND expires_at>clock_timestamp()''',
            (decision_id,claim['run_id'],claim['page'],claim['token'])).rowcount
        if changed!=1:
            raise LeaseLost('Native page lease expired before checkpoint commit')
        if needs_execution and not execution.complete(connection,key,claim['token']):
            raise LeaseLost('Global execution lease expired before checkpoint commit')
    return {'page':claim['page'],'state':decision['state'],'candidate_id':candidate_id,
            'new_candidate':new_candidate,'new_decision':new_decision,'policy_revision':context['policy_revision']}


def cached_candidate(connection, claim):
    """Read one global immutable candidate without invoking an extractor."""
    boundary(connection)
    if type(claim) is not dict or not {'context','page'}.issubset(claim):
        raise ValueError('Native lease claim required')
    context = claim['context']
    key = cache_key(context['content_digest'],claim['page'],context['method_name'],context['method_version'],context['configuration_digest'])
    with connection.transaction():
        row = connection.execute('SELECT candidate_id,candidate FROM public.dentro_iaia_native_candidate WHERE cache_key=%s', (key,)).fetchone()
    if row is None:
        return None
    if digest(canonical(row[1]))!=row[0]:
        raise ValueError('Stored native candidate digest differs')
    return row[1]
