"""Replay Jornal Minas Gerais municipal originals and enroll the exact caderno reader."""

import argparse
from datetime import date
import json
from pathlib import Path
from time import monotonic

from rebuild.listings import jmg_municipal_coverage as publisher
from rebuild.listings.range_gazettes import MG_ARCHIVE_LIMIT
from tools.seed_amm_mg_issuers import _body


def verified(directory):
    """Re-read the retained publisher envelope and compare every printed issuer witness."""
    for path in sorted(directory.glob('????-??-??.json'), reverse=True):
        day = date.fromisoformat(path.stem)
        payload = json.loads(path.read_bytes())
        if (payload.get('root') != publisher.ROOT_ID or payload.get('root_url') != publisher.ROOT
                or payload.get('day') != day.isoformat() or payload.get('adapter') != publisher.PROFILE['adapter']):
            raise ValueError('Jornal Minas Gerais replay does not match the reviewed root')
        originals = payload.get('municipal_originals', ())
        for original in originals:
            edition, = [e for e in payload['editions'] if e['url'] == original['url']]
            raw = _body(directory / 'bodies', original['source_sha256'], MG_ARCHIVE_LIMIT)
            if publisher.document(edition, day, raw, monotonic() + 35) != original:
                raise ValueError('Jornal Minas Gerais replay issuer or original differs')
        yield day, len(originals), list(publisher.witnesses(day, payload))


def main():
    """Verify a historical batch with optional registry and scheduled-reader writes."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('evidence', type=Path)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--due', type=date.fromisoformat)
    args = parser.parse_args()
    if args.due and not args.apply:
        parser.error('--due requires --apply')
    batch = list(verified(args.evidence))
    scopes = {scope for _, _, rows in batch for scope, _ in rows}
    if not scopes:
        parser.error('No verified exact municipal issuer witnesses')
    result = {'dates': len(batch), 'originals': sum(n for _, n, _ in batch), 'scopes': sorted(scopes)}
    if args.apply:
        from rebuild.listings import daily_store
        from rebuild.institutions.sync import connect

        with connect() as connection:
            covered = {scope for scope, in connection.execute("""SELECT DISTINCT scope
                FROM public.dentro_iaia_official_source_history WHERE kind='diario'
                AND scope=ANY(%s)""", (sorted(scopes),))}
            result['registered'] = [scope for day, _, rows in batch for scope in publisher.register(connection, day, rows)]
            result['new_diary_scopes'] = sorted(set(result['registered']) - covered)
            if args.due:
                target = {'root': publisher.ROOT_ID, 'url': publisher.ROOT, 'profile': publisher.PROFILE, 'lookback': 1}
                result['schedule_key'] = daily_store.enroll(connection, 'range', publisher.ROOT_ID['id'], target, args.due)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()
