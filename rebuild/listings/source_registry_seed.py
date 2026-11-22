"""Seed the registry from bounded daily checkpoint history."""
from pathlib import Path

from rebuild.listings.date_range import _bounded_json
from rebuild.listings.pilot_schedule import ROOTS
from rebuild.listings.runner import connect
from rebuild.listings.source_url_registry import record_checkpoint, scopes_for


def seed(connection, scopes, registry=ROOTS):
    """Recover the newest eligible receipt for each scheduled root in the selected scopes."""
    policy = _bounded_json(registry)
    rows = connection.execute("""SELECT target FROM public.dentro_iaia_source_recheck_schedule
        WHERE enabled AND kind='range' ORDER BY schedule_key LIMIT 100""").fetchall()
    result = {}
    for target, in rows:
        root = target['root']
        if scopes.isdisjoint(scopes_for(root,policy)):
            continue
        receipts = connection.execute("""SELECT run_id,publication_day
            FROM public.dentro_iaia_date_range_checkpoint
            WHERE root_id=%s AND payload->>'root_url'=%s AND payload->>'state' IN ('checked','empty')
            ORDER BY publication_day DESC,attempt DESC,run_id LIMIT 12""",
            (root['id'],target['url'])).fetchall()
        result[root['id']] = 'no_matching_verified_receipt'
        for run_id, day in receipts:
            if record_checkpoint(connection,registry,target,run_id,day):
                result[root['id']] = 'verified_receipt_reused'
                break
    return result


def main():
    """Run an explicit registry bootstrap without scheduling extra crawling."""
    import argparse
    import json
    import re
    from rebuild.listings.scope_onboarding import SCOPE_PATTERN

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--registry',type=Path,default=ROOTS)
    parser.add_argument('scopes',nargs='+')
    args = parser.parse_args()
    if len(args.scopes)>32 or not all(re.fullmatch(SCOPE_PATTERN,scope) for scope in args.scopes):
        parser.error('Expected up to 32 known scope keys')
    with connect() as connection:
        print(json.dumps(seed(connection,set(args.scopes),args.registry),sort_keys=True))


if __name__ == '__main__':
    main()
