"""Use the existing banca registry for an appointed organizer in a committed municipal PDF."""

import argparse
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from rebuild.catalog import lifecycle_wire
from rebuild.delivery.contract import digest
from rebuild.listings.dossier_event_authority import opening_act
from rebuild.listings.scout_banca_intake import bind_referral
from rebuild.listings.scope_policy import applicable
from rebuild.listings.scout_pdf_organizer import proof
from rebuild.listings.source_url_registry import _beneficiary_scope


def _current(db, contest):
    row = db.execute("""SELECT s.snapshot,o.envelope,o.envelope_digest
        FROM public.dentro_iaia_official_act_snapshot s JOIN public.dentro_iaia_official_act_outbox o
        USING (contest_id,revision) WHERE s.contest_id=%s ORDER BY s.revision DESC LIMIT 1""",(contest,)).fetchone()
    if row is None:
        raise ValueError('Signed municipal opening unavailable')
    snapshot,envelope,checksum = row
    lifecycle_wire.validate_envelope(envelope)
    if (digest(envelope)!=checksum or envelope['payload']!=lifecycle_wire.public_snapshot(snapshot)
            or snapshot['contest_id']!=str(contest) or snapshot['beneficiary']['level']!='municipal'):
        raise ValueError('Municipal snapshot differs from its committed envelope')
    return snapshot,checksum


def verify_contest(db,contest,day,bodies,work,fetch,*,apply=False,revision=None,token=None):
    """Verify archived originals with public-only requests and bind under the existing contest fence."""
    contest = UUID(str(contest))
    if type(day) is not date or type(apply) is not bool:
        raise ValueError('A bounded dated organizer check is required')
    snapshot,checksum = _current(db,contest)
    if revision is not None and snapshot['revision']!=revision:
        raise ValueError('Signed contest changed before organizer verification')
    opening = opening_act(snapshot)
    if not opening:
        raise ValueError('A unique municipal opening is required')
    scope = _beneficiary_scope(opening['beneficiary'])
    if not scope or not applicable(scope) or snapshot['lifecycle'] in ('cancelled','finalized'):
        raise ValueError('An active municipal PDF opening is required')
    referral = proof(snapshot,opening,scope,bodies,work,fetch,monotonic()+45)
    if apply:
        def guard(locked_contest):
            # bind_referral resolves on an idle connection, then holds this contest's
            # lock during the revision and lease checks and the registry insertion.
            if locked_contest != str(contest) or _current(db,contest)[1] != checksum:
                raise ValueError('Signed contest changed during organizer verification')
            if token is not None and not db.execute("""SELECT 1 FROM public.dentro_iaia_pdf_organizer_check
                    WHERE contest_id=%s AND revision=%s AND token=%s AND state='running'
                    AND next_check>clock_timestamp() FOR UPDATE""", (contest,revision,token)).fetchone():
                raise ValueError('Organizer verification lease expired')

        outcome = bind_referral(db,scope,day,referral,fetch,work=work,
                                opening_executor=referral['opening_executor'],guard=guard)
        if outcome.get('contest_id') != str(contest) or outcome['status'] != 'linked':
            raise ValueError(outcome.get('reason','Signed opening handoff rejected'))
        referral.update(catalog_bindings=[dict(candidate=referral['candidate'],edital_url=referral['edital_url'],**outcome)],
                        catalog_checked_on=day.isoformat())
    return referral


def _claim(db):
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(1313231)")
        return db.execute("""INSERT INTO public.dentro_iaia_pdf_organizer_check AS prior
          (contest_id,revision,token,next_check,state)
          SELECT o.contest_id,o.revision,%s,clock_timestamp()+interval '2 minutes','running'
          FROM public.dentro_iaia_official_act_outbox o
          JOIN LATERAL (SELECT a FROM jsonb_array_elements(o.envelope#>'{payload,acts}') a
                        WHERE a#>>'{identity,kind}'='edital'
                          AND a->>'lifecycle' IN ('edital_published','registration_open','registration_closed')
                        ORDER BY (a->'facts' ? 'corrects_dou_locator') DESC LIMIT 1) opening ON true
          LEFT JOIN public.dentro_iaia_pdf_organizer_check j USING (contest_id,revision)
          WHERE o.acknowledged_at IS NOT NULL AND o.envelope#>>'{payload,beneficiary,level}'='municipal'
            AND o.envelope#>>'{payload,beneficiary,power}' IN ('legislative','executive')
            AND o.envelope#>>'{payload,lifecycle}' NOT IN ('finalized','cancelled')
            AND NOT EXISTS (SELECT 1 FROM public.dentro_iaia_official_act_outbox n
                            WHERE n.contest_id=o.contest_id AND n.revision>o.revision)
            AND NOT EXISTS (SELECT 1 FROM public.dentro_iaia_official_source_history h
                            WHERE h.kind='banca' AND h.evidence->>'contest_id'=o.contest_id::text
                              AND h.evidence->>'opening_url'=opening.a#>>'{source,url}'
                              AND h.evidence->>'opening_sha256'=opening.a#>>'{source,document_digest}'
                              AND h.evidence ? 'opening_executor')
            AND (j.contest_id IS NULL OR (j.state!='linked' AND j.next_check<=clock_timestamp()))
          ORDER BY coalesce(j.next_check,o.acknowledged_at),o.sequence LIMIT 1
          ON CONFLICT(contest_id,revision) DO UPDATE SET token=excluded.token,checked_at=clock_timestamp(),
            next_check=excluded.next_check,state='running',reason=NULL
          WHERE prior.state!='linked' AND prior.next_check<=clock_timestamp()
          RETURNING contest_id,revision,token,(clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date""",
          (uuid4(),)).fetchone()


def _paced_fetch(db, job, fetch, url, deadline):
    host = urlsplit(url).hostname
    if db.execute("""SELECT 1 FROM public.dentro_iaia_pdf_organizer_check
            WHERE retry_host=%s AND retry_after>clock_timestamp() LIMIT 1""", (host,)).fetchone():
        raise ValueError('Organizer host requested backoff')
    response = fetch(url, deadline)
    if response.status in (429, 503):
        now = datetime.now(timezone.utc)
        value = response.headers.get('retry-after', '')
        until = now + timedelta(minutes=15)
        if value.isascii() and value.isdecimal() and len(value) <= 9:
            until = max(until, now + timedelta(seconds=int(value)))
        elif value:
            try:
                stamp = parsedate_to_datetime(value)
                if stamp.tzinfo:
                    until = max(until, stamp)
            except (ValueError, TypeError, OverflowError):
                pass
        db.execute("""UPDATE public.dentro_iaia_pdf_organizer_check SET retry_host=%s,retry_after=%s
            WHERE contest_id=%s AND revision=%s AND token=%s""", (host, until, *job[:3]))
        raise ValueError(f'Organizer host returned HTTP {response.status}')
    return response


def check_one(db, bodies, work, fetch):
    """Check one eligible signed revision independently of the provider's daily quota."""
    job = _claim(db)
    if job is None:
        return None
    contest, revision, token, day = job
    try:
        verify_contest(db, contest, day, bodies, work,
                       lambda url, deadline: _paced_fetch(db, job, fetch, url, deadline),
                       apply=True, revision=revision, token=token)
        state, reason = 'linked', None
    except (OSError, ValueError) as exc:
        state, reason = 'held', str(exc)[:240] or type(exc).__name__
    with db.transaction():
        updated = db.execute("""UPDATE public.dentro_iaia_pdf_organizer_check SET state=%s,reason=%s,
            checked_at=clock_timestamp(),next_check=greatest(clock_timestamp()+interval '1 day', retry_after)
            WHERE contest_id=%s AND revision=%s AND token=%s""", (state,reason,contest,revision,token)).rowcount
    return dict(contest_id=str(contest), revision=revision, state=state if updated else 'lease_lost', reason=reason)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--contest',required=True,type=UUID)
    parser.add_argument('--bodies',required=True,type=Path)
    parser.add_argument('--work',required=True,type=Path)
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    from rebuild.institutions.sync import connect
    from rebuild.listings.source_discovery_worker import _fetch
    with connect() as db:
        day,=db.execute("SELECT (clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date").fetchone()
        print(json.dumps(verify_contest(db,args.contest,day,args.bodies,args.work,_fetch,apply=args.apply)))


if __name__=='__main__':
    main()
