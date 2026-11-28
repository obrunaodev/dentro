"""Serialize current source/policy authority and opaque native-page leases in iaia PG."""
import re
import uuid
from psycopg.types.json import Jsonb

from rebuild.evidence.source import resolve_metadata, _resolve_metadata_locked
from rebuild.evidence.store import read_body
from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import boundary
from rebuild.listings.store import StalePage
from rebuild.native.adapter import inspect_document
from rebuild.extraction.validation import CONFIGURATION, CONFIGURATION_DIGEST,cache_key
from rebuild.extraction import execution

FIELDS = ('source_key','listing_key','publication_id','item_digest','scan_id','route_generation','content_digest',
          'method_name','method_version','configuration_digest','configuration','policy_revision','page_count')


class LeaseLost(ValueError):
    """Only the currently active unexpired lease token may change a page checkpoint."""


class StaleWork(ValueError):
    """The job no longer carries current source observation and decision-policy authority."""


def _identity(value):
    if not isinstance(value,str) or not re.fullmatch(r'[a-f0-9]{64}',value):
        raise ValueError('Canonical run/content digest required')


def _policy(connection):
    connection.execute('SELECT pg_advisory_xact_lock(1313042)')
    row = connection.execute('SELECT revision,rule_version FROM public.dentro_iaia_native_policy ORDER BY revision DESC LIMIT 1').fetchone()
    if row is None or row[1] != 1:
        raise StaleWork('No supported current native policy')
    return row[0]


def advance_policy(connection, expected, reason):
    """Publish a new operator decision revision without invalidating immutable extraction cache."""
    boundary(connection)
    if type(expected) is not int or expected<1 or not isinstance(reason,str) or not 1<=len(reason)<=500:
        raise ValueError('Explicit expected policy revision and reason required')
    with connection.transaction():
        if _policy(connection)!=expected:
            raise StaleWork('Native policy changed')
        connection.execute('INSERT INTO public.dentro_iaia_native_policy(revision,rule_version,reason) VALUES (%s,1,%s)', (expected+1,reason))
    return expected+1


def _context(connection, run_id):
    row = connection.execute('''SELECT source_key,listing_key,publication_id,item_digest,scan_id,route_generation,content_digest,
        method_name,method_version,configuration_digest,configuration,policy_revision,page_count
        FROM public.dentro_iaia_native_run WHERE run_id=%s''', (run_id,)).fetchone()
    if row is None:
        raise ValueError('Unknown native run')
    return dict(zip(FIELDS,row))


def _authorize(connection, context):
    if _policy(connection)!=context['policy_revision']:
        raise StaleWork('Native run uses a superseded decision policy')
    try:
        version = _resolve_metadata_locked(connection, context['source_key'], context['listing_key'], context['publication_id'], context['item_digest'])
    except StalePage:
        raise StaleWork('Native run source is no longer enrolled') from None
    if ((version.scan_id,version.generation)!=(context['scan_id'],context['route_generation'])
            or context['content_digest'] not in [item.content_digest for item in version.attachments]):
        raise StaleWork('Native run carries an older source observation')


def enroll(connection, storage, source, listing, publication, item_digest, content_digest):
    """Inspect verified D1 bytes, then atomically enroll one current per-page native workload."""
    boundary(connection)
    _identity(content_digest)
    version = resolve_metadata(connection,source,listing,publication,item_digest)
    if content_digest not in [item.content_digest for item in version.attachments]:
        raise ValueError('Body is not an acquired attachment of this C version')
    metadata = inspect_document(read_body(connection,storage,content_digest))
    if metadata['document_sha256']!=content_digest or not 1<=metadata['page_count']<=2000:
        raise ValueError('Native metadata differs from verified D1 body')
    with connection.transaction():
        policy = _policy(connection)
        current = _resolve_metadata_locked(connection,source,listing,publication,item_digest)
        if current!=version:
            raise StaleWork('Source changed during native enrollment')
        values = (source,listing,publication,item_digest,version.scan_id,version.generation,content_digest,
                  metadata['method']['name'],metadata['method']['version'],CONFIGURATION_DIGEST,CONFIGURATION,policy,metadata['page_count'])
        run_id = digest(canonical(values))
        connection.execute('''INSERT INTO public.dentro_iaia_native_run
            (run_id,source_key,listing_key,publication_id,item_digest,scan_id,route_generation,content_digest,
             method_name,method_version,configuration_digest,configuration,policy_revision,page_count)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
            (run_id,*values[:10],Jsonb(values[10]),*values[11:]))
        if tuple(_context(connection,run_id).values())!=values:
            raise ValueError('Immutable native run identity conflict')
        inserted = connection.execute('''INSERT INTO public.dentro_iaia_native_page_work(run_id,page)
            SELECT %s,generate_series(1,%s) ON CONFLICT DO NOTHING''', (run_id,metadata['page_count'])).rowcount
    return {'run_id':run_id,'page_count':metadata['page_count'],'new_jobs':inserted,'policy_revision':policy}


def claim_page(connection, run_id, *, page=None, seconds=60):
    """Claim one pending or expired page with a fresh token using PostgreSQL time."""
    boundary(connection)
    _identity(run_id)
    if (page is not None and (type(page) is not int or not 1<=page<=2000)) or type(seconds) is not int or not 1<=seconds<=300:
        raise ValueError('Bounded page and lease lifetime required')
    with connection.transaction():
        context = _context(connection,run_id)
        _authorize(connection,context)
        exhausted = connection.execute('''UPDATE public.dentro_iaia_native_page_work SET state='exhausted',lease_token=NULL,expires_at=NULL,
            failure=%s,completed_at=clock_timestamp() WHERE run_id=%s AND state='leased'
            AND expires_at<=clock_timestamp() AND attempts>=3 RETURNING page''',
            (Jsonb({'code':'lease_attempts_exhausted','next_step':'operator_re_enroll','reason':'Three native claims expired without a checkpoint'}),run_id)).fetchall()
        for (expired_page,) in exhausted:
            key = cache_key(context['content_digest'],expired_page,context['method_name'],context['method_version'],context['configuration_digest'])
            connection.execute('''UPDATE public.dentro_iaia_native_execution_lease SET state='exhausted',lease_token=NULL,expires_at=NULL,
                last_failure=%s WHERE cache_key=%s AND state='leased' AND expires_at<=clock_timestamp() AND attempts>=3''',
                (Jsonb({'code':'global_attempts_exhausted','next_step':'operator_re_enroll'}),key))
        rows = connection.execute('''SELECT page FROM public.dentro_iaia_native_page_work WHERE run_id=%s
            AND attempts<3 AND (state='pending' OR state='leased' AND expires_at<=clock_timestamp())
            AND (%s::integer IS NULL OR page=%s) ORDER BY page LIMIT 2000 FOR UPDATE SKIP LOCKED''', (run_id,page,page)).fetchall()
        for row in rows:
            token = uuid.uuid4()
            key = cache_key(context['content_digest'],row[0],context['method_name'],context['method_version'],context['configuration_digest'])
            state,expiry = execution.acquire(connection,key,token,seconds)
            if state=='busy':
                continue
            if state=='exhausted':
                connection.execute('''UPDATE public.dentro_iaia_native_page_work SET state='exhausted',lease_token=NULL,expires_at=NULL,
                    failure=%s,completed_at=clock_timestamp() WHERE run_id=%s AND page=%s''',
                    (Jsonb({'code':'global_attempts_exhausted','next_step':'operator_re_enroll'}),run_id,row[0]))
                continue
            connection.execute('''UPDATE public.dentro_iaia_native_page_work SET state='leased',lease_token=%s,
                expires_at=coalesce(%s,clock_timestamp()+%s*interval '1 second'),attempts=attempts+1,failure=NULL
                WHERE run_id=%s AND page=%s''',(token,expiry,seconds,run_id,row[0]))
            return {'run_id':run_id,'page':row[0],'token':token,'context':context,'cache_key':key,
                    'execution_token':token if state=='leased' else None}
    return None


def retry_exhausted(connection, run_id, reason):
    """Grant one explicit operator retry budget to exhausted pages of a still-current run."""
    boundary(connection)
    _identity(run_id)
    if not isinstance(reason,str) or not 1<=len(reason)<=500:
        raise ValueError('Explicit operator retry reason required')
    with connection.transaction():
        context = _context(connection,run_id)
        _authorize(connection,context)
        pages = connection.execute("SELECT page FROM public.dentro_iaia_native_page_work WHERE run_id=%s AND state='exhausted' FOR UPDATE",(run_id,)).fetchall()
        for (page,) in pages:
            key = cache_key(context['content_digest'],page,context['method_name'],context['method_version'],context['configuration_digest'])
            connection.execute('''UPDATE public.dentro_iaia_native_execution_lease SET state='available',attempts=0,lease_token=NULL,expires_at=NULL,
                operator_retries=operator_retries+1,last_retry_reason=%s WHERE cache_key=%s
                AND (state='exhausted' OR state='leased' AND expires_at<=clock_timestamp() AND attempts>=3)''',(reason,key))
        return connection.execute('''UPDATE public.dentro_iaia_native_page_work SET state='pending',attempts=0,
            operator_retries=operator_retries+1,last_retry_reason=%s,completed_at=NULL
            WHERE run_id=%s AND state='exhausted' ''', (reason,run_id)).rowcount


def fail_page(connection, claim, error, *, blocked=False):
    """Record an ordinary failure only while its original lease still owns this page."""
    boundary(connection)
    if not isinstance(claim,dict) or not isinstance(error,Exception) or type(blocked) is not bool:
        raise ValueError('Native claim and bounded failure required')
    failure = {'code':type(error).__name__,'reason':str(error)[:500],
               'next_step':'re_enroll' if blocked else 'native_repair'}
    with connection.transaction():
        context = _context(connection,claim['run_id'])
        key = cache_key(context['content_digest'],claim['page'],context['method_name'],context['method_version'],context['configuration_digest'])
        changed = connection.execute('''UPDATE public.dentro_iaia_native_page_work SET state=%s,failure=%s,
            lease_token=NULL,expires_at=NULL,completed_at=clock_timestamp()
            WHERE run_id=%s AND page=%s AND state='leased' AND lease_token=%s AND expires_at>clock_timestamp()''',
            ('blocked' if blocked else 'failed',Jsonb(failure),claim['run_id'],claim['page'],claim['token'])).rowcount==1
        if changed:
            execution.fail(connection,key,claim['token'],failure)
        return changed
