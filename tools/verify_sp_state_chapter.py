"""Run the state Executive daily reader from the public DOE root and retain its dated originals."""
import argparse
from datetime import date, datetime
import json
from pathlib import Path
import time
from uuid import uuid4
from zoneinfo import ZoneInfo

from rebuild.institutions.source import canonical, digest
from rebuild.listings import date_range, source_sp_doe as doe, source_sp_chapter as chapter


ROOT = {'id': 'sp-doe-executivo', 'scope': chapter.SCOPE, 'branch': 'executive', 'kind': 'publication_directory'}
PROFILE = {'adapter': 'portal', 'protocol': chapter.PROTOCOL,
           'hosts': ['www.doe.sp.gov.br', 'do-api-web-search.doe.sp.gov.br']}


def run(day, work):
    """Save the same checkpoint and source bytes used by daily scheduled range observations."""
    work.mkdir(parents=True, exist_ok=True)
    bodies = work / 'bodies'
    bodies.mkdir(exist_ok=True)
    results = date_range.observe((ROOT, doe.ROOT, PROFILE, day), (day, day), bodies, {},
                                 time.monotonic() + 180)
    (work / (day.isoformat() + '.json')).write_bytes(canonical(results))
    return {'date': day.isoformat(), 'state': results['state'], 'sections': len(results.get('archive_coverage', [])),
            'summary_rows': sum(r['listed_acts'] for r in results.get('archive_coverage', [])),
            'originals': len(results['publications']), 'gaps': len(results['gaps'])}


def backfill(day, work):
    """Read a historical edition into the enrolled worker's immutable checkpoint and normal intake queue."""
    from rebuild.listings.runner import connect
    with connect() as connection:
        target = connection.execute('SELECT target FROM public.dentro_iaia_source_recheck_schedule '
                                    'WHERE schedule_key=%s AND enabled',
                                    (digest(canonical(['range', ROOT['id']])),)).fetchone()
        if not target or any(target[0].get(k) != val for k, val in
                             {'root': ROOT, 'url': doe.ROOT, 'profile': PROFILE}.items()):
            raise ValueError('Verified Executive schedule must be enabled first')
        return date_range.run(connection, [(ROOT, doe.ROOT, PROFILE)], (day, day), chapter.PROTOCOL,
                              work, max_tasks=1, seconds=180, blind=True,
                              export_name=f'checkpoints-{uuid4().hex}.jsonl')


def qualify_saved(day, work, *, register=False):
    """Replay archived originals, optionally registering the dated route and its daily schedule."""
    from rebuild.listings import reader_sp_chapter

    data = json.loads((work / (day.isoformat() + '.json')).read_bytes())
    if (data['day'] != day.isoformat() or data['root'] != ROOT or data['root_url'] != doe.ROOT
            or data['adapter'] != PROFILE['adapter'] or data['state'] not in ('partial', 'checked')):
        raise ValueError('No dated state Executive checkpoint for qualification')
    target = {'root': ROOT, 'url': doe.ROOT, 'profile': PROFILE}
    directory = work / 'bodies'
    proof, admitted, held = None, [], []
    for item in data['publications']:
        try:
            if proof is None:
                act, _, _, chain = reader_sp_chapter.verified(data, item, directory)
                proof = dict(chain, root=doe.ROOT, verification=chapter.QUALIFICATION, chapter=chapter.CHAPTER,
                             scope=chapter.SCOPE, edition_day=day.isoformat(), public_url=doe.PUBLIC + act.slug)
            evidence = reader_sp_chapter.replay(data, item, directory, dict(target, publisher_evidence=proof))
            admitted.append(evidence)
        except (ValueError, OSError) as error:
            held.append({'url': item['public_url'], 'reason': str(error)[:180]})
    receipt = {'date': day.isoformat(), 'proof': proof, 'accepted': admitted, 'held': held}
    if not register:
        (work / ('qualification-' + day.isoformat() + '.json')).write_bytes(canonical(receipt))
    summary = {'date': day.isoformat(), 'accepted': len(admitted), 'held': len(held)}
    if register:
        summary['schedule_key'] = _register(day, proof, target)
    return summary


def _register(day, proof, target):
    from rebuild.listings.daily_store import EnrollmentWindow, enroll
    from rebuild.listings.runner import connect
    from rebuild.listings.source_url_registry import _record

    today = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
    if not proof or not 0 <= (today - day).days <= 7:
        raise ValueError('Freshly verified state Executive original required for enrollment')
    with connect() as connection, connection.transaction():
        connection.execute('SELECT pg_advisory_xact_lock(1313093)')
        _record(connection, [chapter.SCOPE], 'diario', chapter.PROTOCOL, today, doe.ROOT, proof)
        key = digest(canonical(['range', ROOT['id']]))
        config = {**target, 'lookback': 2}
        row = connection.execute("SELECT target - 'daily_offset_seconds' FROM public.dentro_iaia_source_recheck_schedule "
                                 'WHERE schedule_key=%s FOR SHARE', (key,)).fetchone()
        if row:
            if row[0] != config:
                raise ValueError('Existing Executive enrollment differs from the reviewed reader')
            return key
    with connect() as connection:
        return enroll(connection, 'range', ROOT['id'], config, today,
                      window=EnrollmentWindow(datetime.now().astimezone(), 1), proof=proof)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', required=True, type=Path)
    parser.add_argument('--date', action='append', dest='days', type=date.fromisoformat, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--qualify-saved', action='store_true')
    mode.add_argument('--backfill', action='store_true', help='Use the enrolled acquisition worker and signed intake')
    parser.add_argument('--register', action='store_true', help='Enroll a freshly qualified retained original')
    options = parser.parse_args()
    if options.register and (not options.qualify_saved or len(options.days) != 1):
        parser.error('Register only one saved, verified edition date')
    for day in options.days:
        if options.backfill:
            result = backfill(day, options.work)
        else:
            result = (qualify_saved(day, options.work, register=options.register) if options.qualify_saved
                      else run(day, options.work))
        print(json.dumps(result), flush=True)
