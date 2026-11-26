"""Requeue previously unsupported reader openings for full evidence verification."""

import argparse
from datetime import date
import json
from pathlib import Path

from rebuild.listings import reader_ciga, reader_intake
from rebuild.listings.range_handoff import _body
from rebuild.listings.range_http import MIB
from rebuild.listings.reader_municipal_opening import qualify


UNSUPPORTED = 'Original act verification is pending for this official reader format'
_OLD_CIGA_HOLDS = [UNSUPPORTED, 'A unique original opening heading is required',
                   'Article lacks an operative original opening declaration']


def _candidates(payload, target, directory):
    from rebuild.listings.reader_compound_correction import inspect

    label = reader_ciga.authority(target)
    seen = set()
    prefix = sum(len(payload.get(key, ())) for key in reader_intake.TYPED)
    for index in range(len(payload[reader_intake.SHARED])):
        lead = reader_intake.publication(payload, index)
        if (lead.get('kind') != 'ciga_original' or lead.get('edition_page') is not None or
                lead.get('pdf_kind') not in ('publisher_original_pdf', 'publisher_rendered_pdf')):
            continue
        version = (lead['url'], lead['doc_sha256'], lead['page_text_sha256'])
        if version in seen:
            continue
        seen.add(version)
        try:
            # Screening only chooses which held row to retry. The normal worker opens
            # the actual PDF and replays every publisher edge before signing.
            text = _body(directory, lead['page_text_sha256'], 16 * MIB).decode()
            args = (target['root']['scope'], label, text, date.fromisoformat(payload['day']),
                    dict(url=lead['resolved_original_url'], document_digest=lead['doc_sha256'],
                         proof_id=lead['act_sha256']))
            if inspect(*args) or qualify(*args)['identity']['kind'] == 'edital':
                yield prefix + index
        except (OSError,ValueError):
            continue


def _municipal_editions(payload, target, directory):
    from rebuild.listings import reader_municipal_issue

    reader_municipal_issue.authority(target)
    prefix = sum(len(payload.get(key, ())) for key in reader_intake.TYPED)
    for index in range(len(payload[reader_intake.SHARED])):
        try:
            reader_municipal_issue.opening_page(reader_intake.publication(payload,index),directory)
        except (OSError,ValueError):
            continue
        yield prefix + index


def recheck(connection, directory, day, *, after=('', '', 0), checkpoints=32, apply=False, family='ciga'):
    """Inspect one date in stable cursor order, preserving attempts and completed deliveries."""
    readers = {'ciga': _candidates, 'municipal-edition': _municipal_editions}
    if (family not in readers or type(day) is not date or not isinstance(directory, Path) or not directory.is_dir()
            or type(checkpoints) is not int or not 1 <= checkpoints <= 128 or type(apply) is not bool
            or not isinstance(after, (tuple, list)) or len(after) != 3
            or not all(isinstance(x, str) for x in after[:2]) or type(after[2]) is not int):
        raise ValueError('A valid CIGA replay date, cursor and bounded batch are required')
    reasons = _OLD_CIGA_HOLDS if family == 'ciga' else [UNSUPPORTED]
    rows = connection.execute('''SELECT root_id,run_id,attempt,input_digest FROM public.dentro_iaia_date_range_checkpoint p
        WHERE publication_day=%s AND root_id LIKE %s AND (root_id,run_id,attempt)>(%s,%s,%s)
          AND EXISTS (SELECT 1 FROM public.dentro_iaia_official_act_intake i WHERE
          (i.run_id,i.root_id,i.publication_day,i.attempt)=(p.run_id,p.root_id,p.publication_day,p.attempt)
          AND i.state='held' AND i.reason=ANY(%s))
        ORDER BY root_id,run_id,attempt LIMIT %s''', (day, family+'-%', *after, reasons, checkpoints + 1)).fetchall()
    found, updated, held_routes = 0, 0, 0
    for root, run, attempt, inputs in rows[:checkpoints]:
        key = (run, root, day, attempt)
        payload, = connection.execute('''SELECT payload FROM public.dentro_iaia_date_range_checkpoint
                 WHERE (run_id,root_id,publication_day,attempt)=(%s,%s,%s,%s)''', key).fetchone()
        try:
            target = reader_intake.verified_target(connection, root, day, inputs, payload)
            ordinals = list(readers[family](payload, target, directory))
        except ValueError:
            held_routes += 1
            continue
        if not ordinals:
            continue
        where = ''' WHERE (run_id,root_id,publication_day,attempt)=(%s,%s,%s,%s)
                  AND ordinal=ANY(%s) AND state='held' AND reason=ANY(%s) AND claim_token IS NULL AND tries<5'''
        args = (*key, ordinals, reasons)
        found += connection.execute('SELECT count(*) FROM public.dentro_iaia_official_act_intake' + where, args).fetchone()[0]
        if apply:
            updated += connection.execute("""UPDATE public.dentro_iaia_official_act_intake
                  SET state='pending',reason=NULL,available_at=clock_timestamp()""" + where, args).rowcount
    return dict(checkpoints=min(len(rows), checkpoints), eligible=found, queued=updated, held_routes=held_routes,
                next_cursor=rows[checkpoints - 1][:3] if len(rows) > checkpoints else None)


def main():
    """Inspect historical holds by default and submit only on explicit request."""
    from rebuild.listings.runner import connect
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date', type=date.fromisoformat, required=True)
    parser.add_argument('--bodies', type=Path, required=True)
    parser.add_argument('--after', type=json.loads, default=['', '', 0])
    parser.add_argument('--checkpoints', type=int, default=32)
    parser.add_argument('--family', choices=('ciga','municipal-edition'), default='ciga')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    with connect() as connection:
        print(json.dumps(recheck(connection, args.bodies.resolve(), args.date, after=args.after,
                                 checkpoints=args.checkpoints, apply=args.apply, family=args.family)))


if __name__ == '__main__':
    main()
