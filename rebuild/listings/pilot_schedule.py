"""Enroll approved publisher and institution roots once on the pilot's shared authority."""
import argparse
from datetime import date, timedelta
import json
from pathlib import Path
from psycopg.types.json import Jsonb

from rebuild.institutions.source import canonical, digest
from rebuild.listings import daily_store
from rebuild.listings.date_range import roots_and_profiles, run_identity
from rebuild.listings.runner import connect

ROOTS = Path(__file__).with_name('pilot_sources.json')
PROFILES = ROOTS.with_name('range_sources.json')


def _preserve_legacy_targets(connection, key, target):
    root, url, profile, lookback = (target[field] for field in ('root','url','profile','lookback'))
    if profile['adapter'] not in ('dou','mg-jornal','dom'):
        return
    rows = connection.execute('''SELECT observation_day,result->>'run_id',result->>'root_id'
        FROM public.dentro_iaia_source_recheck_observation
        WHERE schedule_key=%s AND state IN ('complete','incomplete') AND target IS NULL''', (key,)).fetchall()
    days = []
    for day, run, root_id in rows:
        first = date.fromordinal(max(date.min.toordinal(), day.toordinal() - lookback))
        window = first, day - timedelta(days=1)
        # Older observations may predate this configuration. Only bind a proven match.
        if root_id == root['id'] and run == run_identity([(root,url,profile)], window, 'daily-'+day.isoformat()):
            days.append(day)
    if days:
        connection.execute('''UPDATE public.dentro_iaia_source_recheck_observation SET target=%s
            WHERE schedule_key=%s AND target IS NULL AND observation_day=ANY(%s)''', (Jsonb(target),key,days))


def _refresh_reader(connection, key, previous, target):
    with connection.transaction():
        # Check for pending observations after acquiring the lock so a racing finish is visible.
        locked = connection.execute('''SELECT 1 FROM public.dentro_iaia_source_recheck_schedule
            WHERE schedule_key=%s AND target=%s AND enabled AND lease_token IS NULL FOR UPDATE''',
            (key,Jsonb(previous))).fetchone()
        if locked is None:
            return 'update_deferred'
        updated = connection.execute('''UPDATE public.dentro_iaia_source_recheck_schedule AS s
            SET target=%s WHERE schedule_key=%s
            AND NOT EXISTS (SELECT 1 FROM public.dentro_iaia_source_recheck_observation o
                            WHERE o.schedule_key=s.schedule_key AND o.observation_day=s.due_day AND o.state='pending')''',
            (Jsonb(target),key)).rowcount
        if updated:
            _preserve_legacy_targets(connection,key,previous)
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
        if old is not None and 'scope_bootstrap' in old[0]:
            target['scope_bootstrap'] = old[0]['scope_bootstrap']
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
