"""Claim and run one due daily check of a reviewed official source."""
import argparse
from datetime import date, datetime, timedelta, timezone
from functools import partial
import json
import os
from pathlib import Path
import sys
import time

from psycopg import OperationalError

from rebuild.core.encoding import canonical, digest
from rebuild.listings import daily_store, date_range, routes, runner
from rebuild.listings.protocol import fetch_page
from rebuild.transport.http import issuer_contexts
from rebuild.listings.store import StalePage
from rebuild.institutions.sync import boundary


def enroll_range(connection, registry, profiles, root_id, first_day, lookback):
    """Schedule one selected source from the existing reviewed range configuration."""
    if not isinstance(root_id, str) or not root_id or type(lookback) is not int or not 1 <= lookback <= 31:
        raise ValueError('Select one reviewed root and a 1–31 day lookback')
    root, url, profile = date_range.roots_and_profiles(registry, profiles, [root_id])[0]
    return daily_store.enroll(connection, 'range', root_id,
                              {'root': root, 'url': url, 'profile': profile, 'lookback': lookback}, first_day)


def _handoff_bounds(policy, active):
    return (active is not None and active['adapter'] == 'handoff-v1'
            and policy['effective_from'] <= active['handoff']['window'][0]
            <= active['handoff']['window'][1] <= policy['effective_until'])


def enroll_handoff(connection, source, listing, first_day):
    """Schedule a currently enrolled notice handoff within its reviewed date scope."""
    _, policy, active = routes.current(connection, source, listing)
    if not _handoff_bounds(policy, active):
        raise ValueError('A current handoff with a reviewed publication window is required')
    return daily_store.enroll(connection, 'handoff', [source, listing],
                              {'source': source, 'listing': listing}, first_day)


def _retry_in(seconds):
    return datetime.now(timezone.utc) + timedelta(seconds=seconds)


def _mg_dispatch(connection, job, root, window, work, observation, tls_issuers):
    from rebuild.listings import daily_mg_editions, range_mg_sweep

    if job.previous is not None and job.previous['phase'] == daily_mg_editions.PHASE:
        return _mg_edition_dispatch(connection, job, root, window, work, observation, tls_issuers)
    sweep = range_mg_sweep.advance(connection, root, window, work, observation, max_tasks=8, seconds=120,
                                   contexts=_range_contexts(connection, tls_issuers), retry_gaps=True,
                                   claim_token=job.token.hex)
    receipt = {'root_id': root[0]['id'], 'phase': 'mg_galleries', 'mg_gallery_sweep': sweep}
    if 'roster_run_id' in sweep:
        receipt.update(run_id=sweep['roster_run_id'], checkpoint_file=sweep['roster_checkpoint_file'])
    if sweep['state'] in ('pending', 'busy'):
        return 'pending', receipt, _retry_in(5)
    if sweep['state'] in ('complete', 'partial'):
        return 'pending', dict(receipt, phase=daily_mg_editions.PHASE), _retry_in(5)
    return 'incomplete', receipt, None


def _mg_edition_dispatch(connection, job, root, window, work, observation, tls_issuers):
    from rebuild.listings import daily_mg_editions

    receipt = job.previous
    contexts = _range_contexts(connection, tls_issuers)
    try:
        progress = daily_mg_editions.advance(connection, root, window, work, observation,
                                             receipt['mg_gallery_sweep'], job.day,
                                             receipt.get('mg_edition_handoff'), contexts)
    except (ValueError, FileNotFoundError) as error:
        progress = {**receipt.get('mg_edition_handoff', {}), 'state': 'blocked', 'reason': str(error)[:240]}
    receipt = dict(receipt, mg_edition_handoff=progress)
    if progress['state'] == 'pending':
        return 'pending', receipt, _retry_in(5)
    # The SEPLAG handoff covers its listed editais. Other recruiting sources still have coverage gaps.
    return 'incomplete', receipt, None


def _acquire_handoffs(connection, root, profile, window, work, receipt, notice_policy, federal_directories):
    from rebuild.listings import daily_notice_handoff

    if (notice_policy is not None and profile['adapter'] == 'mg-jornal'
            and profile.get('protocol') != 'jmg-municipal-print'):
        from rebuild.listings import notice_event_recheck

        try:
            handoff = daily_notice_handoff.advance(work, receipt, notice_policy)
        except (KeyError, OSError, ValueError) as error:
            handoff = {'status': 'blocked', 'reason': str(error)[:240]}
        receipt['notice_acquisition'] = handoff
        if handoff['status'] not in ('blocked', 'no_scoped_notice') and handoff.get('artifact_dir'):
            from rebuild.catalog.daily_notice_delivery import deliver_handoff

            try:
                artifact = (work / handoff['artifact_dir']).resolve()
                if not artifact.is_relative_to((work / 'notice-handoffs').resolve()):
                    raise ValueError('Notice artifact lies outside the acquisition directory')
                delivery = deliver_handoff(connection, artifact, notice_policy)
                notice_event_recheck.register(connection, root['id'], artifact, delivery)
                from rebuild.listings.pilot_schedule import ROOTS
                from rebuild.listings.source_url_registry import record_event

                record_event(connection, ROOTS, root, window[1], notice_policy, delivery, handoff['artifact_dir'])
                receipt['notice_delivery'] = delivery
            except (KeyError, OSError, ValueError) as error:
                receipt['notice_delivery'] = {'status': 'blocked', 'reason': str(error)[:240]}
        delivery = receipt.get('notice_delivery', {})
        followup = notice_event_recheck.advance(connection, root['id'], window, work, notice_policy)
        if followup is not None:
            receipt['notice_event_recheck'] = followup
        return (handoff['status'] not in ('complete_supported_graph', 'no_scoped_notice')
                or delivery.get('status') == 'blocked' or delivery.get('unprocessed', 0) > 0
                or any(a['status'] == 'held' for a in delivery.get('attempts', ()))
                or followup is not None and not followup['verified'])
    if (federal_directories is not None and profile['adapter'] == 'dou'
            and root['id'] == 'federal-publication-discovery'):
        try:
            handoff = federal_directories(work, receipt, window=window, connection=connection)
        except (KeyError, OSError, ValueError) as error:
            handoff = {'status': 'blocked', 'reason': str(error)[:240]}
        # Directory fanout is separate evidence and cannot certify the DOU observation.
        receipt['institution_acquisition'] = handoff
    return False


def _range_dispatch(connection, job, work, observer, tls_issuers, notice_policy=None, federal_directories=None):
    root, url, profile = (job.target[key] for key in ('root', 'url', 'profile'))
    window, starting = date_range.scheduled_window(job.target, job.day)
    roots = [(root, url, profile)]
    retry = job.previous is not None and job.previous['phase'] == 'retry'
    observation = 'daily-' + job.day.isoformat()
    if root['id'] == 'mg-active-recruitment' and profile.get('active_index_family') == 'mg':
        state, receipt, retry_at = _mg_dispatch(connection, job, roots[0], window, work, observation, tls_issuers)
        return state, dict(receipt, scope_bootstrap=starting), retry_at
    if observer is None:
        observer = partial(date_range.observe, contexts=_range_contexts(connection, tls_issuers))
    # Late workers cannot replace another claim's exported checkpoint file.
    export = f'checkpoints-{job.token.hex}.jsonl'
    result = date_range.run(connection, roots, window, observation, work,
                            max_tasks=10, seconds=120, retry_gaps=retry, observer=observer, export_name=export,
                            blind=starting)
    states = result['states']
    receipt = {'root_id': root['id'], 'run_id': result['run_id'], 'checkpoint_file': export,
               'states': states, 'task_count': result['task_count'], 'retries_pending': result['retries_pending'],
               'failed_retries': len(result['failed_retries_with_preserved_evidence']), 'phase': 'observe',
               'scope_bootstrap': starting}
    if states.get('pending'):
        return 'pending', dict(receipt, phase='retry' if retry else 'observe'), _retry_in(1)
    if result['retries_pending']:
        return 'pending', dict(receipt, phase='retry'), _retry_in(60)
    from rebuild.listings.pilot_schedule import ROOTS
    from rebuild.listings.source_url_registry import record_checkpoint

    record_checkpoint(connection, ROOTS, job.target, result['run_id'], window[1])
    if profile.get('gazette_root'):
        from rebuild.listings import authority_rechecks, pilot_schedule

        gazette, = date_range.roots_and_profiles(pilot_schedule.ROOTS,pilot_schedule.PROFILES,[profile['gazette_root']])
        related = authority_rechecks.follow(connection,root['id'],result['run_id'],window,gazette,work,observer,job.token.hex)
        receipt['authority'] = related
        if related['state'] == 'pending':
            return 'pending', dict(receipt,phase='authority'), _retry_in(3)
        if related['state'] == 'incomplete':
            return 'incomplete', receipt, None
    if root['id'] in ('mg-executive', 'mg-publication'):
        from rebuild.listings.range_member_channels import scheduled_mg_routes

        if root['id'] == 'mg-publication' or job.previous is None or 'mg_member_routes' not in job.previous:
            receipt['mg_member_routes'] = scheduled_mg_routes(connection, job.day, work)
        else:
            receipt['mg_member_routes'] = job.previous['mg_member_routes']
    if 'directory' in profile and 'member_discovery' in profile:
        from rebuild.listings import nightly_roster

        member_export = 'checkpoints-' + digest(canonical(['members',job.token.hex]))[:32] + '.jsonl'
        related = nightly_roster.advance(connection,roots[0],window,result['run_id'],work,observation=observation,
                                        export_name=member_export,observer=observer,max_tasks=4,seconds=85)
        receipt['member_archives'] = related
        if related['state'] == 'pending':
            return 'pending', dict(receipt,phase='members'), _retry_in(5)
        if root['id'] == 'mg-executive' and receipt['mg_member_routes']['state'] == 'awaiting_counterpart':
            receipt['mg_member_routes'] = scheduled_mg_routes(connection, job.day, work)
        if related['state'] != 'complete':
            return 'incomplete', receipt, None
    acquisition_incomplete = _acquire_handoffs(connection, root, profile, window, work, receipt,
                                               notice_policy, federal_directories)
    incomplete = states.get('partial') or states.get('blocked') or acquisition_incomplete
    return ('incomplete' if incomplete else 'complete'), receipt, None


def _handoff_dispatch(connection, job, fetcher, public_storage):
    source, listing = (job.target[key] for key in ('source', 'listing'))
    generation, policy, active = routes.current(connection, source, listing)
    receipt = {'source': source, 'listing': listing, 'route_generation': generation}
    lower, upper = policy['effective_from'], policy['effective_until']
    if not _handoff_bounds(policy, active) or not lower <= job.day.isoformat() <= job.local_day.isoformat() <= upper:
        return 'unavailable', dict(receipt, reason='inactive_or_outside_reviewed_handoff_scope'), None
    # The immutable handoff window stays fixed. Daily identity changes only its numeric revision.
    revision = 1 + int(digest(canonical(['daily', job.key, job.day.isoformat(), active['revision']])), 16)
    try:
        result = runner.run(connection, source, listing, dict(active, revision=revision),
                            seconds=120, route_generation=generation, fetcher=fetcher,
                            public_storage=public_storage)
    except StalePage:
        return 'pending', dict(receipt, reason='handoff_cursor_or_route_changed'), _retry_in(1)
    receipt.update({key: result[key] for key in ('scan_id', 'status', 'documents', 'acquired_documents',
                    'next_page', 'gaps', 'pending_tasks', 'deferred_tasks', 'retry_exhausted_tasks')})
    if result['pending_tasks']:
        return 'pending', receipt, _retry_in(1)
    if result['next_retry_at'] is not None:
        return 'pending', receipt, datetime.fromisoformat(result['next_retry_at'])
    return ('complete' if result['status'] == 'complete_supported_graph' else 'incomplete'), receipt, None


def _range_contexts(connection, path):
    if path is None:
        return None
    hosts = connection.execute('''SELECT DISTINCT jsonb_array_elements_text(target->'profile'->'hosts')
        FROM public.dentro_iaia_source_recheck_schedule WHERE kind='range' ''').fetchall()
    from rebuild.listings.pilot_schedule import PROFILES, ROOTS
    from rebuild.listings.date_range import roots_and_profiles

    reviewed = {host for _, _, profile in roots_and_profiles(ROOTS, PROFILES, [])
                for host in profile['hosts']}
    return issuer_contexts(path, reviewed | {host for host, in hosts})


def run_one(connection, work, *, tls_issuers=None, public_storage=None,
            range_observer=None, handoff_fetcher=fetch_page, notice_policy=None, federal_directories=None):
    """Run one bounded slice and return the evidence identifiers only if the lease settles."""
    boundary(connection)
    if not isinstance(work, Path):
        raise ValueError('A persistent local evidence directory is required')
    job = daily_store.claim(connection)
    if job is None:
        return {'state': 'idle'}
    if job.kind == 'range':
        state, result, retry_at = _range_dispatch(connection, job, work, range_observer, tls_issuers, notice_policy,
                                                  federal_directories)
    else:
        state, result, retry_at = _handoff_dispatch(connection, job, handoff_fetcher, public_storage)
    identity = {'schedule_key': job.key, 'observation_day': job.day.isoformat()}
    if not daily_store.finish(connection, job, state, result, retry_at):
        return dict(identity, state='lease_lost')
    return dict(identity, state=state, result=result, next_attempt=retry_at.isoformat() if retry_at else None)


def _parser():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    scan = commands.add_parser('run')
    scan.add_argument('--work', type=Path, required=True)
    scan.add_argument('--interval', type=int, help='Poll every 5–300 seconds until stopped')
    scan.add_argument('--tls-issuers', type=Path, help='Reviewed intermediate issuer certificates for registered roots')
    scan.add_argument('--public-pdf-storage', action='store_true', help='Use the existing public PDF storage settings')
    range_config = commands.add_parser('enroll-range')
    range_config.add_argument('--roots', type=Path, required=True)
    range_config.add_argument('--profiles', type=Path, default=Path(__file__).with_name('range_sources.json'))
    range_config.add_argument('--root', required=True)
    range_config.add_argument('--lookback', type=int, required=True)
    handoff = commands.add_parser('enroll-handoff')
    handoff.add_argument('--source', required=True)
    handoff.add_argument('--listing', required=True)
    sigpub = commands.add_parser('enroll-sigpub')
    sigpub.add_argument('--scope', required=True)
    sigpub.add_argument('--lookback', type=int, default=2)
    ciga = commands.add_parser('enroll-ciga')
    ciga.add_argument('--scope', required=True)
    ciga.add_argument('--lookback', type=int, default=2)
    for enroll in (range_config, handoff, sigpub, ciga):
        enroll.add_argument('--due', type=date.fromisoformat, required=True)
    for command in ('pause', 'resume'):
        commands.add_parser(command).add_argument('--schedule', required=True)
    return parser


def _run_command(args):
    from rebuild.listings.daily_notice_handoff import (
        advance_federal_directories, federal_transport, load_federal_directories, load_policy,
    )

    storage = runner.configured_public_storage() if args.public_pdf_storage else None
    policy_path = os.getenv('DENTRO_DAILY_NOTICE_HANDOFF_POLICY')
    notice_policy = load_policy(Path(policy_path)) if policy_path else None
    federal_path = os.getenv('DENTRO_DAILY_FEDERAL_DIRECTORY_POLICY')
    federal_directories = None
    if federal_path:
        configuration = load_federal_directories(Path(federal_path))
        issuer_path = os.getenv('DENTRO_DAILY_FEDERAL_DIRECTORY_ISSUERS')
        boundary = federal_transport(configuration, Path(issuer_path)) if issuer_path else None
        federal_directories = partial(advance_federal_directories, configuration=configuration, fetcher=boundary)
    if args.interval is not None:
        from rebuild.listings.daily_registry_enrollment import RegistrySweep
        registry_sweep = RegistrySweep()

    def observe():
        with runner.connect() as connection:
            if args.interval is not None:
                report = registry_sweep.advance(connection, datetime.now(timezone.utc))
                if report:
                    print(json.dumps(report, sort_keys=True), flush=True)
            return run_one(connection, args.work, tls_issuers=args.tls_issuers, public_storage=storage,
                           notice_policy=notice_policy, federal_directories=federal_directories)
    _poll(observe, args.interval)


def _poll(observe, interval, wait=time.sleep):
    delay = interval
    while True:
        try:
            result = observe()
        except (OperationalError, OSError) as error:
            if interval is None:
                raise
            delay = min(delay * 2, 300)
            print(json.dumps({'state': 'worker_error', 'error': type(error).__name__, 'retry_seconds': delay}),
                  file=sys.stderr, flush=True)
            wait(delay)
        else:
            print(json.dumps(result, sort_keys=True), flush=True)
            if interval is None:
                return
            delay = interval
            # The database already fences every route and its retry. Poll slowly only when it is idle.
            wait(interval if result['state'] in ('idle', 'lease_lost') else 1)


def main():
    parser = _parser()
    args = parser.parse_args()
    if args.command == 'run':
        if args.interval is not None and not 5 <= args.interval <= 300:
            parser.error('Polling interval must be between 5 and 300 seconds')
        _run_command(args)
        return
    with runner.connect() as connection:
        if args.command == 'enroll-range':
            key = enroll_range(connection, args.roots, args.profiles, args.root, args.due, args.lookback)
            result = {'schedule_key': key, 'kind': 'range'}
        elif args.command == 'enroll-handoff':
            key = enroll_handoff(connection, args.source, args.listing, args.due)
            result = {'schedule_key': key, 'kind': 'handoff'}
        elif args.command == 'enroll-sigpub':
            from rebuild.listings.range_sigpub import enroll

            result = {'schedule_keys': enroll(connection, args.scope, args.due, args.lookback), 'kind': 'range'}
        elif args.command == 'enroll-ciga':
            from rebuild.listings.range_ciga import enroll

            result = {'schedule_keys': enroll(connection, args.scope, args.due, args.lookback), 'kind': 'range'}
        else:
            enabled = args.command == 'resume'
            daily_store.set_enabled(connection, args.schedule, enabled)
            result = {'schedule_key': args.schedule, 'enabled': enabled}
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
