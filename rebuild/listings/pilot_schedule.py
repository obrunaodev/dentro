"""Enroll approved publisher and institution roots once on the pilot's shared authority."""
import argparse
from datetime import date
import json
from pathlib import Path
from psycopg.types.json import Jsonb

from rebuild.institutions.source import canonical, digest
from rebuild.listings import daily_store
from rebuild.listings.date_range import roots_and_profiles
from rebuild.listings.runner import connect

ROOTS = Path(__file__).with_name('pilot_sources.json')
PROFILES = ROOTS.with_name('range_sources.json')


def _refresh_reader(connection, key, previous, target):
    # An in-flight observation must finish against its original configuration, including bounded retries.
    updated = connection.execute('''UPDATE public.dentro_iaia_source_recheck_schedule AS s
        SET target=%s WHERE schedule_key=%s AND target=%s AND enabled AND lease_token IS NULL
        AND NOT EXISTS (SELECT 1 FROM public.dentro_iaia_source_recheck_observation o
                        WHERE o.schedule_key=s.schedule_key AND o.observation_day=s.due_day AND o.state='pending')''',
        (Jsonb(target),key,Jsonb(previous))).rowcount
    return 'reader_updated' if updated else 'update_deferred'


def enroll_pilot(connection, registry, profiles, due, overlap, *, refresh=False):
    """Preserve existing schedules and surface any incompatible reader for explicit reconciliation."""
    if type(due) is not date or type(overlap) is not int or not 1 <= overlap <= 31:
        raise ValueError('A calendar date and a 1–31 day overlap are required')
    result = []
    for root, url, profile in roots_and_profiles(registry,profiles,[]):
        key = digest(canonical(['range',root['id']]))
        old = connection.execute('''SELECT target,enabled FROM public.dentro_iaia_source_recheck_schedule
            WHERE schedule_key=%s''',(key,)).fetchone()
        target = dict(root=root,url=url,profile=profile,lookback=overlap)
        if old is None:
            daily_store.enroll(connection,'range',root['id'],target,due)
            status = 'enrolled'
        elif not old[1]:
            status = 'paused'
        elif old[0] != target:
            status = _refresh_reader(connection,key,old[0],target) if refresh else 'configuration_differs'
        else:
            status = 'already_scheduled'
        result.append({'source':root['id'],'scope':root['scope'],'branch':root['branch'],'schedule':status})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--roots', type=Path, default=ROOTS)
    parser.add_argument('--profiles', type=Path, default=PROFILES)
    parser.add_argument('--due', required=True, type=date.fromisoformat)
    parser.add_argument('--overlap', type=int, default=2)
    parser.add_argument('--refresh-reviewed', action='store_true',
                        help='Apply reviewed settings to idle routes while preserving their due date and receipts')
    args = parser.parse_args()
    with connect() as connection:
        rows = enroll_pilot(connection,args.roots,args.profiles,args.due,args.overlap,refresh=args.refresh_reviewed)
    print(json.dumps(rows))


if __name__ == '__main__':
    main()
