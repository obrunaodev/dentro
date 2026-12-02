"""Keep daily complete-edital leads and their bounded evidence decisions in PostgreSQL."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.core.encoding import canonical, digest
from rebuild.listings import inlabs_listing
from rebuild.listings.daily_dou_store import selected_checkpoint
from rebuild.listings.date_range import run_identity, scheduled_window
from rebuild.listings.range_store import _current_locked
from rebuild.institutions.sync import boundary


def unread(connection):
    """Select one settled official source-day for independent inclusion of full editais."""
    boundary(connection)
    row = connection.execute('''SELECT s.schedule_key,o.observation_day,d.day::date,reader.target,o.result
        FROM public.dentro_iaia_source_recheck_observation o
        JOIN public.dentro_iaia_source_recheck_schedule s USING (schedule_key)
        CROSS JOIN LATERAL (SELECT coalesce(o.target,s.target) AS target) reader
        CROSS JOIN LATERAL generate_series(o.observation_day-(
            CASE WHEN reader.target#>>'{scope_bootstrap,day}'=to_char(o.observation_day,'YYYY-MM-DD')
              THEN (reader.target#>>'{scope_bootstrap,days}')::int
              ELSE (reader.target->>'lookback')::int END),
                                           o.observation_day-1,interval '1 day') d(day)
        WHERE s.kind='range' AND o.state IN ('complete','incomplete')
          AND reader.target#>>'{profile,adapter}' IN ('dou','mg-jornal','dom')
          AND NOT EXISTS (
            SELECT 1 FROM public.dentro_iaia_daily_edition_read r
            WHERE (r.schedule_key,r.observation_day,r.publication_day)=(s.schedule_key,o.observation_day,d.day::date)
              AND (r.next_attempt IS NULL OR r.next_attempt>clock_timestamp()))
        ORDER BY o.recorded_at,s.schedule_key,d.day LIMIT 1''').fetchone()
    if row is None:
        return None
    schedule, observed, day, target, result = row
    root, url, profile = (target[key] for key in ('root','url','profile'))
    window, starting = scheduled_window(target, observed)
    run = run_identity([(root,url,profile)], window, 'daily-'+observed.isoformat(), blind=starting)
    if (result['run_id'], result['root_id'], result['retries_pending']) != (run,root['id'],0):
        raise ValueError('Settled edition does not belong to its scheduled official root')
    attempt, input_digest, receipt, payload = selected_checkpoint(connection,run,root['id'],day)
    if (input_digest != digest(canonical([root,url,profile,day.isoformat()]))
            or (payload['root'],payload['root_url'],payload['window'],payload['day'],payload['adapter'])
            != (root,url,[point.isoformat() for point in window],day.isoformat(),profile['adapter'])):
        raise ValueError('Edition checkpoint input differs from its official root')
    return {'schedule':schedule,'observed':observed,'day':day,'run':run,'root':root['id'],
            'attempt':attempt,'receipt':receipt,'payload':payload}


def _same_candidate(left, right):
    # The same observation can be routed through two listings. Content and act identity stay exact.
    def stable(value):
        return {key:stable(item) if key=='publication' else item for key,item in value.items()
                if key not in ('listing_url','excerpt','detail_url')}
    return stable(left)==stable(right)


def key(candidate):
    """Use the publisher's act identity across daily overlap and repeated observations."""
    if (type(candidate) is not dict or candidate.get('source') not in ('dou','mg','bh')
            or not isinstance(candidate.get('publication_id'),str)
            or not 1<=len(candidate['publication_id'])<=128 or len(canonical(candidate))>64_000):
        raise ValueError('Bounded official edition candidate required')
    return digest(canonical([candidate['source'],candidate['publication_id']]))


def retain(connection, work, candidates, reason=None, *, withheld=()):
    """Seal a source-day only after each bounded candidate has been inserted or fenced."""
    boundary(connection)
    if not 0<=len(candidates)<=1000:
        raise ValueError('Edition lead count out of bounds')
    pairs = [(key(candidate),candidate) for candidate in candidates
             if (candidate['source'],candidate['publication_id']) not in withheld]
    with connection.transaction():
        checkpoint_locked(connection,work)
        inserted = connection.execute('''INSERT INTO public.dentro_iaia_daily_edition_read AS prior
            (schedule_key,observation_day,publication_day,receipt_digest,state,reason)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (schedule_key,observation_day,publication_day)
            DO UPDATE SET state=excluded.state,reason=excluded.reason,next_attempt=NULL
            WHERE prior.receipt_digest=excluded.receipt_digest AND prior.next_attempt<=clock_timestamp()''',
            (work['schedule'],work['observed'],work['day'],work['receipt'],
             'unresolved' if reason else 'read',reason)).rowcount
        if not inserted:
            return 0
        identities = {identity for identity,_ in pairs} | {
            key({'source':source,'publication_id':publication_id}) for source,publication_id in withheld}
        # Serialize positive observations and ambiguity markers for the same official act.
        for identity in sorted(identities):
            connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,1313098))',(identity,))
        for source,publication_id in sorted(withheld):
            identity = key({'source':source,'publication_id':publication_id})
            connection.execute('''INSERT INTO public.dentro_iaia_daily_edition_conflict (candidate_id,receipt_digest)
                VALUES (%s,%s) ON CONFLICT DO NOTHING''',(identity,work['receipt']))
            connection.execute('''UPDATE public.dentro_iaia_daily_edition_intake SET
                conflict_at=clock_timestamp(),issue='conflicting_official_observation'
                WHERE candidate_id=%s AND conflict_at IS NULL''',(identity,))
        _insert(connection,work,pairs)
    return len(pairs)


def _insert(connection, work, pairs):
    """Insert each candidate once; a different later observation of the same act fences it as a conflict."""
    for identity,candidate in pairs:
        connection.execute('''INSERT INTO public.dentro_iaia_daily_edition_intake
            (candidate_id,source_kind,publication_day,run_id,root_id,checkpoint_attempt,receipt_digest,candidate,
             conflict_at,issue)
            SELECT %s,%s,%s,%s,%s,%s,%s,%s,conflict.detected_at,
               CASE WHEN conflict.detected_at IS NOT NULL THEN 'conflicting_official_observation' END
            FROM (VALUES (1)) AS single LEFT JOIN public.dentro_iaia_daily_edition_conflict conflict
              ON conflict.candidate_id=%s ON CONFLICT DO NOTHING''',
            (identity,candidate['source'],work['day'],work['run'],work['root'],work['attempt'],
             work['receipt'],Jsonb(candidate),identity))
        prior, = connection.execute('''SELECT candidate FROM public.dentro_iaia_daily_edition_intake
            WHERE candidate_id=%s FOR UPDATE''',(identity,)).fetchone()
        if not _same_candidate(prior,candidate):
            connection.execute('''UPDATE public.dentro_iaia_daily_edition_intake
                SET conflict_at=clock_timestamp(),issue='conflicting_official_observation'
                WHERE candidate_id=%s AND conflict_at IS NULL''',(identity,))


def unread_inlabs(connection):
    """Select the oldest INLABS listing day the worker has not read, with its receipt re-checked."""
    boundary(connection)
    row = connection.execute('''SELECT c.publication_day,c.run_id,c.attempt,c.receipt_digest,c.payload
        FROM public.dentro_iaia_date_range_checkpoint c
        WHERE c.root_id=%s AND NOT EXISTS (SELECT 1 FROM public.dentro_iaia_inlabs_listing_read r
                                           WHERE r.publication_day=c.publication_day)
        ORDER BY c.publication_day LIMIT 1''',(inlabs_listing.ROOT,)).fetchone()
    if row is None:
        return None
    day, run, attempt, receipt, payload = row
    if digest(canonical(payload))!=receipt or payload.get('adapter')!=inlabs_listing.ADAPTER:
        raise RuntimeError('Stored INLABS listing digest differs')
    return {'day':day,'run':run,'root':inlabs_listing.ROOT,'attempt':attempt,'receipt':receipt,'payload':payload}


def portal_listed(connection, day):
    """Whether the portal listing already gave rows for this day; its editais then entered through it."""
    boundary(connection)
    row = connection.execute('''SELECT 1 FROM public.dentro_iaia_date_range_checkpoint
        WHERE publication_day=%s AND payload->>'adapter'='dou'
          AND jsonb_array_length(coalesce(payload->'publications','[]'::jsonb))>0 LIMIT 1''',(day,)).fetchone()
    return row is not None


def retain_inlabs(connection, work, candidates, reason=None):
    """Mark one INLABS listing day read and insert its candidates in the same transaction."""
    boundary(connection)
    if not 0<=len(candidates)<=1000:
        raise ValueError('Edition lead count out of bounds')
    pairs = [(key(candidate),candidate) for candidate in candidates]
    with connection.transaction():
        inserted = connection.execute('''INSERT INTO public.dentro_iaia_inlabs_listing_read
            (publication_day,receipt_digest,state,candidates,reason) VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT DO NOTHING''',(work['day'],work['receipt'],'unresolved' if reason else 'read',
                                       len(pairs),reason)).rowcount
        if not inserted:
            return 0
        for identity,_ in sorted(pairs):
            connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,1313098))',(identity,))
        _insert(connection,work,pairs)
    return len(pairs)

def defer(connection,work,reason):
    """Back off missing retained material without blocking unrelated official source days."""
    boundary(connection)
    with connection.transaction():
        checkpoint_locked(connection,work)
        connection.execute('''INSERT INTO public.dentro_iaia_daily_edition_read AS prior
            (schedule_key,observation_day,publication_day,receipt_digest,state,reason,attempts,next_attempt)
            VALUES (%s,%s,%s,%s,'unresolved',%s,1,clock_timestamp()+interval '1 minute')
            ON CONFLICT (schedule_key,observation_day,publication_day) DO UPDATE SET
              attempts=prior.attempts+1,reason=excluded.reason,
              next_attempt=CASE WHEN prior.attempts<4 THEN clock_timestamp()+prior.attempts*interval '2 minutes' END
            WHERE prior.receipt_digest=excluded.receipt_digest AND prior.next_attempt<=clock_timestamp()''',
            (work['schedule'],work['observed'],work['day'],work['receipt'],reason[:500]))


def checkpoint_locked(connection, work):
    """Fence later checkpoint attempts before committing approval or catalog visibility."""
    latest = _current_locked(connection,work['run'],work['root'],work['day'])
    # A failed retry leaves the earlier partial checkpoint selected by daily acquisition.
    if latest is not None and latest[0]==2 and latest[3]['state']=='blocked' and work['attempt']==1:
        from rebuild.listings.range_store import _lookup
        latest = _lookup(connection,work['run'],work['root'],work['day'],attempt=1)
        if latest is not None and latest[3]['state']!='partial':
            latest = None
    if latest is None or (latest[0],latest[2])!=(work['attempt'],work['receipt']):
        raise ValueError('Official edition checkpoint is no longer current')
    return latest[3]


_FIELDS = ('id','source','day','run','root','attempt','receipt','candidate','state','manifest','approval','attempts')
_READ = '''candidate_id,source_kind,publication_day,run_id,root_id,checkpoint_attempt,
           receipt_digest,candidate,state,manifest,approval,attempts'''


def checkpoint(connection, work):
    """Read the currently selected official source receipt outside the processing lock."""
    attempt, _, receipt, payload = selected_checkpoint(connection,work['run'],work['root'],work['day'])
    if (attempt,receipt)!=(work['attempt'],work['receipt']):
        raise ValueError('Official edition checkpoint is no longer current')
    return payload


def read(connection, identity):
    """Read one candidate for review without holding a lock during verification."""
    boundary(connection)
    row = connection.execute(f'SELECT {_READ} FROM public.dentro_iaia_daily_edition_intake WHERE candidate_id=%s',
                             (identity,)).fetchone()
    return dict(zip(_FIELDS,row,strict=True)) if row else None


def claim(connection):
    """Lease either capture or publication preparation without retaining database locks."""
    boundary(connection)
    token = uuid4()
    row = connection.execute(f'''UPDATE public.dentro_iaia_daily_edition_intake
        SET lease=%s,leased_until=clock_timestamp()+interval '5 minutes' WHERE candidate_id=(
            SELECT candidate_id FROM public.dentro_iaia_daily_edition_intake
            WHERE state IN ('discovered','approved') AND conflict_at IS NULL AND next_attempt<=clock_timestamp()
              AND (lease IS NULL OR leased_until<=clock_timestamp())
            ORDER BY CASE state WHEN 'approved' THEN 0 ELSE 1 END,next_attempt,candidate_id
            LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING {_READ}''',(token,)).fetchone()
    return dict(zip(_FIELDS,row,strict=True),token=token) if row else None


def lease_locked(connection, work):
    """Fence the active state, approval and lease before a capture or publication write."""
    return connection.execute('''SELECT 1 FROM public.dentro_iaia_daily_edition_intake
        WHERE candidate_id=%s AND conflict_at IS NULL AND state=%s AND lease=%s
          AND leased_until>clock_timestamp() FOR UPDATE''',(work['id'],work['state'],work['token'])).fetchone() is not None


def capture(connection, work, manifest):
    """Record captured material once while its discovery and work lease are current."""
    with connection.transaction():
        checkpoint_locked(connection,work)
        if not lease_locked(connection,work):
            return 'lease_lost'
        connection.execute('''UPDATE public.dentro_iaia_daily_edition_intake SET manifest=%s,state='captured',
            attempts=0,lease=NULL,leased_until=NULL,issue=NULL WHERE candidate_id=%s''',(Jsonb(manifest),work['id']))
    return 'captured'


def approve(connection, work, decision):
    """Store one exact evidence review and promote only its still-current capture."""
    with connection.transaction():
        checkpoint_locked(connection,work)
        row = connection.execute('''SELECT state,manifest,approval FROM public.dentro_iaia_daily_edition_intake
            WHERE candidate_id=%s AND conflict_at IS NULL FOR UPDATE''',(work['id'],)).fetchone()
        if row and row[2]==decision and row[1]==work['manifest']:
            return row[0]
        if row != ('captured',work['manifest'],None):
            raise ValueError('Complete-edital approval no longer matches the captured evidence')
        connection.execute('''UPDATE public.dentro_iaia_daily_edition_intake SET state='approved',
            approval=%s,next_attempt=clock_timestamp() WHERE candidate_id=%s''',(Jsonb(decision),work['id']))
    return 'approved'


def failed(connection, work, reason, *, retry):
    """Preserve unresolved evidence with a finite acquisition retry budget."""
    with connection.transaction():
        if not lease_locked(connection,work):
            return 'lease_lost'
        attempts = work['attempts']+1
        state = work['state'] if retry and attempts<5 else 'held'
        connection.execute('''UPDATE public.dentro_iaia_daily_edition_intake SET state=%s,attempts=%s,issue=%s,
            next_attempt=clock_timestamp()+interval '2 minutes',lease=NULL,leased_until=NULL
            WHERE candidate_id=%s''',(state,attempts,reason[:500],work['id']))
    return state


def wait(connection, work, reason, *, minutes=30):
    """Release a lease to retry later without spending an attempt: the source has not published yet."""
    if type(minutes) is not int or not 1 <= minutes <= 1440:
        raise ValueError('Bounded wait required')
    with connection.transaction():
        if not lease_locked(connection, work):
            return 'lease_lost'
        connection.execute('''UPDATE public.dentro_iaia_daily_edition_intake SET issue=%s,
            next_attempt=clock_timestamp()+make_interval(mins => %s),lease=NULL,leased_until=NULL
            WHERE candidate_id=%s''', (reason[:500], minutes, work['id']))
    return 'waiting'
