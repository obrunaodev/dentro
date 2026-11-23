"""Validate original SINJ editions and deliver their explicit authorizations."""
import argparse
from datetime import date
import json
from pathlib import Path
from time import monotonic

from rebuild.catalog.act_delivery import publish_act
from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.listings import sinj_authorizations, sinj_followups, source_sinj_archive
from rebuild.catalog.sinj_followup_delivery import deliver
from rebuild.listings.sinj_parent_opening import recover
from rebuild.listings.date_range import _bounded_json, roots_and_profiles
from rebuild.listings.pilot_schedule import ROOTS, PROFILES
from rebuild.listings.range_http import MAX_RESPONSE, OfficialFetch
from rebuild.listings.runner import connect


def acquire(root_id, day, work, *, registry=ROOTS, profiles=PROFILES, followups=False, recover_as_of=None):
    """Read one reviewed regional journal from its directory and retain the original bytes."""
    root,url,profile = roots_and_profiles(registry,profiles,[root_id])[0]
    policy = _bounded_json(registry)
    scopes = policy['scope_bindings'][root['scope']]
    powers = policy['branch_bindings'][root['branch']]
    if (profile['adapter'] != 'sinj' or len(scopes) != 1 or scopes[0]['level'] != 'state'
            or powers != ['executive']):
        raise ValueError('Expected a reviewed state executive SINJ reader')
    territory = dict(level='state',power='executive',jurisdiction_uf=scopes[0]['uf'],jurisdiction_city=None)
    deadline = monotonic()+100
    fetch = OfficialFetch(url,profile,work,deadline)

    def request(target, _deadline):
        return fetch(target,parent=None if target == url else url,limit=MAX_RESPONSE)

    config = dict(url=url,journal=profile['journal'],masthead=profile['masthead'])
    records = {}
    notices = {}
    for proof,pages in source_sinj_archive.scan(config,work,deadline,request,(day,day)):
        if followups:
            for notice in sinj_followups.collect(proof, pages):
                notices[notice['proof_id']] = notice
            continue
        for record in sinj_authorizations.collect(proof,pages,territory):
            key,_ = validate_evidence(record)
            if key in records and records[key] != record:
                raise ValueError('Conflicting authorization evidence in one publication day')
            records[key] = record
    if recover_as_of is not None:
        return territory, [(notice, recover(notice, territory, recover_as_of,
                            lambda window: source_sinj_archive.scan(config, work, deadline, request, window)))
                           for notice in list(notices.values())[:4]]
    return (territory, list(notices.values())) if followups else list(records.values())


def main():
    """Acquire fresh evidence on every invocation and optionally publish it."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',required=True)
    parser.add_argument('--day',required=True,type=date.fromisoformat)
    parser.add_argument('--work',required=True,type=Path)
    parser.add_argument('--publish',action='store_true')
    parser.add_argument('--followups',action='store_true', help='Use the exact-opening notice lane')
    parser.add_argument('--recover-parent', action='store_true', help='Review missing original editais without publishing')
    args = parser.parse_args()
    if args.recover_parent and (not args.followups or args.publish):
        parser.error('Parent recovery is a read-only follow-up review')
    args.work.mkdir(parents=True,exist_ok=True)
    records = acquire(args.root,args.day,args.work,followups=args.followups,
                      recover_as_of=date.today() if args.recover_parent else None)
    if args.recover_parent:
        territory, recovered = records
        print(json.dumps({'territory': territory, 'results': [
            {'notice': notice['identifier'], 'opening': opening} for notice, opening in recovered]},
            ensure_ascii=False))
        return
    if args.followups and args.publish:
        territory, notices = records
        with connect() as db:
            print(json.dumps([{'identifier': notice['identifier'], **deliver(db, notice, territory)}
                              for notice in notices], ensure_ascii=False))
        return
    if args.followups:
        territory, notices = records
        print(json.dumps({'territory': territory, 'notices': [
            {key: value for key, value in notice.items() if key != 'opening_context'}
            for notice in notices]}, ensure_ascii=False))
        return
    if not args.publish:
        print(json.dumps(records,ensure_ascii=False))
        return
    with connect() as db:
        print(json.dumps([{**publish_act(db,record),'identifier':record['identity']['identifier']}
                          for record in records]))


if __name__ == '__main__':
    main()
