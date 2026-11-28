"""Advance a qualified daily DOU intake to an exact historical catalog reference."""

import argparse
from itertools import groupby
import json
import time

from psycopg import OperationalError
from psycopg.errors import DeadlockDetected, LockNotAvailable, QueryCanceled

from rebuild.extraction.queue import StaleWork, _identity
from rebuild.listings.range_dou_pages import PUBLICATION_ID
from rebuild.institutions.sync import connect
from rebuild.listings.store import StalePage
from rebuild.institutions.sync import boundary
from rebuild.catalog.act_evidence import read_native_window
from rebuild.catalog.act_identity_policy import _exact_heading
from rebuild.catalog.act_identity_store import _source_configuration
from rebuild.catalog.act_scope import DAILY_REFERENCE_ACTOR, _retain_scope_locked
from rebuild.catalog.act_scope_policy import bind_scope, reviewed_locators, scope_identity
from rebuild.catalog.contest_identity_store import assign_contest_identity
from rebuild.catalog.contest_opening import derive_opening
from rebuild.catalog.offering_policy import _ROLE, _SPECIALTY_ROLE, _numbered_heading, derive_role, same_opening_block
from rebuild.catalog.offering_store import assign_offering
from rebuild.catalog.official_publisher import _current_intake_locked, enqueue_initial_official_reference
from rebuild.catalog.opening_act_store import assign_opening_act


_MAX_DECLARATION_ROWS = 32
_MAX_DECLARATION_WORDS = 384
_LOCK = 1313018


class _Hold(ValueError):
    """A supported intake lacks an unambiguous catalog proof."""


def _scope(snapshot, page, first, stop):
    locator = {key:page[key] for key in ('page','candidate_id','decision_id','decision_digest')}
    source = snapshot['source']
    locators = reviewed_locators({'version':1,'receipt_binding':source['receipt_binding'],
                                  'fragments':[{**locator,'part':0,'start':first,'stop':stop}]})
    proof,fragments = bind_scope(snapshot,locators)
    return locators,{'scope_id':scope_identity(source['document_digest'],locators),'proof':proof,'fragments':fragments}


def _opening_scope(snapshot, page, rows, direct):
    reader = direct['policy']['reader']
    headings = [index for index,row in enumerate(rows)
                if (words := tuple(word['text'] for word in row)) == _exact_heading(reader,words)]
    if len(headings)!=1:
        raise _Hold('opening_heading_unproven')
    heading, = headings
    start = rows[heading][0]['order']
    candidates = []
    for row in rows[heading+2:heading+_MAX_DECLARATION_ROWS]:
        stop = row[-1]['order']+1
        if stop-start>_MAX_DECLARATION_WORDS:
            break
        if row[-1]['text'].endswith('.'):
            proposal = _scope(snapshot,page,start,stop)
            if derive_opening(direct['qualification_id'],direct['policy'],proposal[1]) is not None:
                candidates.append(proposal)
    if len(candidates)!=1:
        raise _Hold('opening_declaration_unproven')
    return candidates[0]


def _role_scope(snapshot, page, rows, direct):
    policy = direct['policy']
    approved = {text for text in policy['reader']['required_text']
                if _ROLE.fullmatch(text) is not None or _SPECIALTY_ROLE.fullmatch(text) is not None}
    if len(approved)!=1:
        raise _Hold('exact_role_policy_unavailable')
    candidates = []
    for row in rows:
        literal = ' '.join(word['text'] for word in row)
        # The qualified caption omits the printed numbering prefix of a grouped role.
        caption = literal.partition(' ')[2] if _numbered_heading(literal) else literal
        if caption not in approved:
            continue
        proposal = _scope(snapshot,page,row[0]['order'],row[-1]['order']+1)
        role = derive_role(direct['qualification_id'],policy,proposal[1])
        if role is not None:
            candidates.append((proposal,role))
    if len(candidates)!=1:
        raise _Hold('complete_role_heading_unproven')
    proposal,role = candidates[0]
    if role['designation']['area'] is None and 'numbered_heading' not in role:
        raise _Hold('official_reference_area_unprinted')
    return proposal


def _validated_scopes(snapshot, direct):
    reader = direct['policy']['reader']
    if reader['gazette_name']!='Diário Oficial da União' or reader['section']!='3' or snapshot['page_count']!=1:
        raise _Hold('unsupported_official_source')
    page, = snapshot['pages']
    if page['state']!='native_evidence':
        raise _Hold(page['reason'])
    words = page['words']
    rows = [list(row) for _,row in groupby(words,lambda word:round(word['bbox'][1]))]
    opening,role = _opening_scope(snapshot,page,rows,direct),_role_scope(snapshot,page,rows,direct)
    if not same_opening_block(words,opening[1]['fragments'][0],role[1]['fragments'][0]):
        raise _Hold('opening_block_unproven')
    return opening,role


def _retain_scopes(connection, identity, scopes, qualification_id):
    publication,run_id,origin_id = identity
    with connection.transaction():
        connection.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        results = []
        for kind,(locators,scope) in zip(('opening','role'),scopes,strict=True):
            reason = f'Exact C2 policy {qualification_id} validated the complete native {kind}.'
            result = _retain_scope_locked(connection,locators,scope['proof'],DAILY_REFERENCE_ACTOR,reason)
            if result['status']!='verified':
                raise _Hold(result['reason'])
            results.append(result['proof_id'])
        # The two ranges become visible together after the native and intake fences agree.
        if not _current_intake_locked(connection,run_id,origin_id,publication):
            raise _Hold('daily_intake_unavailable')
    return results


def _assign(connection, opening, role):
    contest = assign_contest_identity(connection,opening)
    if contest['status']!='assigned':
        raise _Hold(contest['reason'])
    contest_id = contest['contest_id']
    act = assign_opening_act(connection,contest_id,opening)
    if act['status']!='assigned':
        raise _Hold(act['reason'])
    offering = assign_offering(connection,opening,role)
    if offering['status']!='assigned':
        raise _Hold(offering['reason'])
    return contest_id


def progress(connection, *, publication_id, run_id, origin_id):
    """Queue or replay one qualified durable intake through the existing typed and signed lane."""
    boundary(connection)
    if not connection.autocommit or type(publication_id) is not str or not PUBLICATION_ID.fullmatch(publication_id):
        raise ValueError('An exact daily DOU publication and autocommit connection are required')
    _identity(run_id)
    _identity(origin_id)
    stage = 'authority'
    try:
        direct = _source_configuration(connection,run_id)
        if direct is None:
            raise _Hold('exact_source_policy_unavailable')
        snapshot = read_native_window(connection,run_id,origin_id,first_page=1,limit=1)
        stage = 'native_scope'
        scopes = _validated_scopes(snapshot,direct)
        opening,role = _retain_scopes(connection,(publication_id,run_id,origin_id),scopes,direct['qualification_id'])
        stage = 'typed_identity'
        contest = _assign(connection,opening,role)
        stage = 'publication'
        outcome = enqueue_initial_official_reference(connection,contest,opening,role,intake_id=publication_id)
        if 'sequence' not in outcome:
            raise _Hold(outcome['reason'])
        return {'status':'revision_queued','sequence':outcome['sequence'],'message_id':outcome['message_id']}
    except _Hold as error:
        return {'status':'held','stage':stage,'reason':str(error)}
    except (StaleWork,StalePage):
        return {'status':'held','stage':stage,'reason':'current_evidence_unavailable'}


def _record(connection, identity, outcome):
    connection.execute('''UPDATE public.dentro_iaia_daily_dou_intake SET catalog_checked_at=clock_timestamp(),
        catalog_status=%s,catalog_reason=%s,catalog_sequence=%s
        WHERE (publication_id,native_run_id,origin_id)=(%s,%s,%s) AND state='qualified'
          AND catalog_status IS DISTINCT FROM 'revision_queued' ''',
        (outcome['status'],outcome.get('reason'),outcome.get('sequence'),*identity))


def run_once(connection, *, limit=8):
    """Process a short durable slice, giving untried and older attempts priority."""
    boundary(connection)
    if type(limit) is not int or not 1<=limit<=32 or not connection.autocommit:
        raise ValueError('A bounded daily publication slice with autocommit is required')
    locked, = connection.execute('SELECT pg_try_advisory_lock(%s)',(_LOCK,)).fetchone()
    if not locked:
        return {'status':'busy'}
    try:
        rows = connection.execute('''SELECT publication_id,native_run_id,origin_id
            FROM public.dentro_iaia_daily_dou_intake
            WHERE state='qualified' AND conflict_at IS NULL AND catalog_status IS DISTINCT FROM 'revision_queued'
              AND (catalog_checked_at IS NULL OR catalog_checked_at<=clock_timestamp()-interval '5 minutes')
            ORDER BY catalog_checked_at NULLS FIRST,qualified_at,publication_id LIMIT %s''',(limit,)).fetchall()
        results = []
        for identity in rows:
            publication,run_id,origin_id = identity
            try:
                outcome = progress(connection,publication_id=publication,run_id=run_id,origin_id=origin_id)
            except (ValueError,DeadlockDetected,LockNotAvailable,QueryCanceled) as error:
                outcome = {'status':'validation_error','reason':type(error).__name__}
            _record(connection,identity,outcome)
            results.append({'publication_id':publication,**outcome})
        return {'status':'checked','intakes':results}
    finally:
        if not connection.closed:
            connection.execute('SELECT pg_advisory_unlock(%s)',(_LOCK,))


def main():
    """Run a bounded catalog publication slice or poll at a configured interval."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('run',))
    parser.add_argument('--interval',type=int,choices=range(15,601),metavar='15–600')
    args = parser.parse_args()
    while True:
        try:
            with connect() as connection:
                result = run_once(connection)
        except (OperationalError,QueryCanceled) as error:
            if args.interval is None:
                raise
            result = {'status':'retry_next_poll','error_type':type(error).__name__}
        print(json.dumps(result,sort_keys=True),flush=True)
        if args.interval is None:
            return
        time.sleep(args.interval)


if __name__=='__main__':
    main()
