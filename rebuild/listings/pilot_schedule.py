"""Enroll approved publisher and institution roots once on the pilot's shared authority."""
import argparse
from datetime import date
import json
from pathlib import Path

from rebuild.institutions.source import canonical, digest
from rebuild.listings import daily_store
from rebuild.listings.date_range import roots_and_profiles
from rebuild.listings.runner import connect

ROOTS = Path(__file__).with_name('pilot_sources.json')
PROFILES = ROOTS.with_name('range_sources.json')


def enroll_pilot(connection, registry, profiles, due, overlap):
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
            status = 'configuration_differs'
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
    args = parser.parse_args()
    with connect() as connection:
        rows = enroll_pilot(connection,args.roots,args.profiles,args.due,args.overlap)
    print(json.dumps(rows))


if __name__ == '__main__':
    main()
