"""Replay retained AMM-MG observations and enroll one shared daily reader."""

import argparse
from datetime import date
import json
from pathlib import Path
import re
from time import monotonic

from rebuild.institutions.source import digest
from rebuild.listings import amm_mg_issuer_coverage as coverage, source_amm_mg as publisher
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_http import MAX_RESPONSE, MIB


def _body(directory, checksum, limit):
    if not isinstance(checksum, str) or not re.fullmatch('[a-f0-9]{64}', checksum):
        raise ValueError('Invalid replay body digest')
    path = directory / checksum
    if path.is_symlink() or not 0 < path.stat().st_size <= limit:
        raise ValueError('Invalid replay body reference')
    raw = path.read_bytes()
    if digest(raw) != checksum:
        raise ValueError(f'Replay body hash differs: {checksum}')
    return raw


def _replay(document, day, directory):
    listing = _body(directory, document['listing_sha256'], MIB)
    extra = document['listing_url'] == publisher.CALENDAR + '/extra'
    if publisher.originals(listing, day, extra).get(document['number']) != document['url']:
        raise ValueError('Replay calendar did not advertise the original')
    pdf = _body(directory, document['document_sha256'], MAX_RESPONSE)
    pages = _pdf_text(pdf, monotonic() + 35, raw_order=True)
    text = _body(directory, document['page_text_sha256'], 16 * MIB)
    if ('\f'.join(pages).encode() != text or len(pages) != document['pages']
            or publisher.printed_issuers(pages, day, document['number']) != document['issuers']):
        raise ValueError('Replay original text or issuer witnesses differ')


def verified(source):
    """Verify every advertised original, retained text and exact scope before registration."""
    for path in sorted(source.glob('????-??-??.json'), reverse=True):
        day = date.fromisoformat(path.stem)
        observation = json.loads(path.read_bytes())
        if (observation.get('root') != publisher.ROOT_ID or observation.get('root_url') != publisher.ROOT
                or observation.get('day') != day.isoformat() or observation.get('adapter') != 'portal'):
            raise ValueError('Replay checkpoint does not match the shared AMM-MG root and day')
        originals = list(coverage._documents(observation, day))
        if originals != observation.get('original_documents', []):
            raise ValueError('Replay checkpoint is missing original acquisition evidence')
        for document in originals:
            _replay(document, day, source / 'bodies')
        yield day, len(originals), list(coverage.witnesses(day, observation))


def main():
    """Verify historical publisher evidence, with optional registry and daily enrollment writes."""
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
        parser.error('No original issue contains an exact municipal issuer')
    result = {'dates': len(batch), 'originals': sum(n for _, n, _ in batch),
              'scopes': sorted(scopes)}
    if args.apply:
        from rebuild.listings import daily_store
        from rebuild.listings.runner import connect

        with connect() as connection:
            covered = {scope for scope, in connection.execute("""SELECT DISTINCT scope
                FROM public.dentro_iaia_official_source_history WHERE kind='diario'
                AND scope=ANY(%s)""", (sorted(scopes),))}
            result['registered'] = [scope for day, _, rows in batch for scope in coverage.register(connection, day, rows)]
            result['new_diary_scopes'] = sorted(set(result['registered']) - covered)
            if args.due:
                target = {'root': publisher.ROOT_ID, 'url': publisher.ROOT, 'profile': publisher.PROFILE, 'lookback': 1}
                result['schedule_key'] = daily_store.enroll(connection, 'range', publisher.ROOT_ID['id'], target, args.due)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()
