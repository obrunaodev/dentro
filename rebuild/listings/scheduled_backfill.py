"""Replay dated coverage from a registered reader without changing its daily schedule."""

import argparse
from datetime import date, timedelta
from functools import partial
import json
from pathlib import Path

from rebuild.institutions.source import canonical, digest
from rebuild.listings import date_range
from rebuild.listings.range_http import OfficialFetch, issuer_contexts


def backfill(connection, key, start, end, work, *, tasks, seconds, tls=None, fetch_class=OfficialFetch, expected_identity=None):
    """Resume one explicit window on an enabled daily reader."""
    if (type(start) is not date or type(end) is not date or
            not timedelta(0) <= end - start <= timedelta(days=30) or
            not 1 <= tasks <= 10 or not 1 <= seconds <= 180):
        raise ValueError('Choose up to 31 dates, 10 tasks and 180 seconds')
    row = connection.execute("""
        SELECT target FROM public.dentro_iaia_source_recheck_schedule
        WHERE schedule_key=%s AND kind='range' AND enabled
    """, (key,)).fetchone()
    if row is None:
        raise ValueError('An enabled range schedule is required')
    target, = row
    root, url, profile = (target[name] for name in ('root', 'url', 'profile'))
    if expected_identity is not None and (root, url, profile) != expected_identity:
        raise ValueError('Registered route changed before historical acquisition')
    window = (start, end)
    roots = [(root, url, profile)]
    observation = 'scheduled-backfill-v1'
    # Keep the same checkpoint identity across invocations, with a unique export per plan.
    export = 'checkpoints-' + digest(canonical([key, roots, start.isoformat(), end.isoformat()]))[:32] + '.jsonl'
    contexts = issuer_contexts(tls, set(profile['hosts']), selected_only=True) if tls else {}
    return date_range.run(connection, roots, window, observation, work,
                          max_tasks=tasks, seconds=seconds, retry_gaps=True, blind=True,
                          observer=partial(date_range.observe, contexts=contexts, fetch_class=fetch_class), export_name=export)


def main():
    """Run one bounded backfill batch for an existing source schedule."""
    from rebuild.listings.runner import connect

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('schedule_key')
    parser.add_argument('--start', type=date.fromisoformat, required=True)
    parser.add_argument('--end', type=date.fromisoformat, required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--tls-issuers', type=Path)
    parser.add_argument('--tasks', type=int, default=4)
    parser.add_argument('--seconds', type=int, default=90)
    args = parser.parse_args()
    with connect() as connection:
        result = backfill(connection, args.schedule_key, args.start, args.end, args.work,
                          tasks=args.tasks, seconds=args.seconds, tls=args.tls_issuers)
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
