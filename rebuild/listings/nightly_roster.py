"""Advance a verified directory's durable member traversal by one bounded slice."""
from datetime import date
from pathlib import Path
import re

from rebuild.listings.date_range import observe, run
from rebuild.listings.range_member_channels import refresh_trf6_routes
from rebuild.listings.range_members import member_tasks, transient_members


def advance(connection, root_task, window, roster_run, work, *, observation, export_name,
            observer=observe, max_tasks=10, seconds=95):
    """Expand one committed directory and resume its independent member checkpoints."""
    if (not isinstance(work, Path) or not isinstance(roster_run, str)
            or not re.fullmatch('[a-f0-9]{64}', roster_run) or type(max_tasks) is not int or not 1 <= max_tasks <= 10
            or type(seconds) is not int or not 1 <= seconds <= 120
            or not isinstance(window, tuple) or len(window) != 2
            or any(type(day) is not date for day in window) or not 0 <= (window[1] - window[0]).days <= 365
            or not isinstance(observation, str) or not re.fullmatch('[A-Za-z0-9_.-]{1,80}', observation)):
        raise ValueError('Bounded nightly roster inputs required')
    root, _, profile = root_task
    key = {'root_id': root['id'], 'roster_run': roster_run, 'phase': 'members'}
    if 'directory' not in profile or 'member_discovery' not in profile:
        return dict(key, state='unavailable', reason='nightly_roster_policy_unavailable')
    try:
        tasks = member_tasks(connection, [root_task], roster_run, window, work / 'bodies')
    except (ValueError, OSError) as error:
        return dict(key, state='unavailable', reason=str(error)[:240])
    retries = transient_members(connection, tasks, window, observation)
    receipt = run(connection, tasks, window, observation, work, observer=observer, export_name=export_name,
                  max_tasks=max_tasks, seconds=seconds, retry_gaps=bool(retries), retry_roots=retries,
                  reader_parents={child['id']: (roster_run, root['id']) for child, _, _ in tasks})
    states = receipt['states']
    remaining = len(transient_members(connection, tasks, window, observation))
    if states.get('pending') or remaining:
        state = 'pending'
    else:
        state = 'partial' if states.get('partial') or states.get('blocked') else 'complete'
    report = {**key, **receipt, 'state': state, 'checkpoint_file': export_name, 'retries_pending': remaining}
    if profile['member_discovery'].get('trf6_administrative_notices'):
        try:
            route = refresh_trf6_routes(connection, roster_run, root_task, window, receipt['run_id'], tasks,
                                        work / 'bodies')
        except (ValueError, OSError) as error:
            route = {'state': 'unavailable', 'evidence': {'reason': str(error)[:240]}}
        if route is not None:
            report['trf6_route'] = {'state': route['state'], 'evidence': route['evidence']}
    return report
