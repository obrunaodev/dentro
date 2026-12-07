"""Blind measurement: resolve every dossier-queue contest with a release, without claiming or writing.

Inputs are the queue, the stored approved openings and the release's reviewed directories; no expected answer is
read. Each line records the opening, the event and the documents tab so it can be scored against evidence later.
"""
import json, os, sys, time
from pathlib import Path
from rebuild.listings import runner, dossier_queue, dossier_manifest
from rebuild.listings import dossier_event_authority as authority
from rebuild.listings.dossier_event_discovery import EventFetch, resolve
from rebuild.listings.dossier_events import read_directories
from rebuild.events.act_snapshots_evidence import act_key

label = sys.argv[1]
DIRS = read_directories(os.environ['DOSSIER_DIRECTORIES'])
storage, artifacts, scratch = runner.configured_public_storage(), Path('/artifacts'), Path('/tmp/ev')
scratch.mkdir(mode=0o700, exist_ok=True)
with runner.connect() as connection:
    rows = connection.execute('''SELECT contest_id,generation,act_revision,candidate_id,edition_digest,attempts,state
        FROM public.dentro_iaia_dossier_queue ORDER BY contest_id''').fetchall()
    for contest, generation, revision, candidate, edition, attempts, state in rows:
        job = dossier_queue.Job(contest, generation, revision, candidate.strip() if candidate else None, edition,
                                attempts, None)
        began, out = time.monotonic(), {'tree': label, 'contest': str(contest), 'queue_state': state}
        try:
            with connection.transaction():
                work, snapshot = authority.current(connection, job)
                expected, act = authority.prepare(connection, work, snapshot)
                appointment = authority.linked_appointment(snapshot, act)
            out['opening'] = expected._asdict()
            root = work['candidate']['source_url'] if work else act['source']['url']
            fetch = EventFetch(root, scratch, time.monotonic() + 90, network=None)
            source = authority.source_for(work, act, artifacts, storage, fetch)
            if source['url'] != fetch.root and work is not None:
                fetch.grant(source['url'])
                fetch.seen.add(source['url'])
            appointment_source = None
            if appointment:
                appointment_source = authority.act_source(appointment, fetch, parent=source['url'])
                appointment_source['act_key'] = act_key(appointment['identity'])
            proof = resolve(expected, source, fetch, directories=DIRS, appointment=appointment_source)
        except Exception as error:  # noqa: BLE001 - measured, as run_one records it
            proof = {'state': 'pending', 'issue': f'{type(error).__name__}: {error}'[:240]}
        out.update(state=proof['state'], issue=proof.get('issue'))
        if proof['state'] == 'resolved':
            event = proof['event']
            out['event'] = {key: event.get(key) for key in ('organizer', 'reader', 'id', 'url', 'title')}
            pages = []
            for route in dossier_manifest.initial_routes(event):
                try:
                    page = dossier_manifest.manifest(proof, route, scratch, time.monotonic() + 60, None)
                    pages.append({'tab': route['tab'], 'entries': len(page['entries']), 'gaps': sorted(page['gaps']),
                                  'row_issues': sorted({e['issue'] for e in page['entries'] if 'issue' in e}),
                                  'urls': [e.get('url') for e in page['entries']]})
                except Exception as error:  # noqa: BLE001
                    pages.append({'tab': route['tab'], 'error': f'{type(error).__name__}: {error}'[:160]})
            out['manifest'] = pages
        out['seconds'] = round(time.monotonic() - began, 1)
        print(json.dumps(out, ensure_ascii=False, default=str), flush=True)
    connection.rollback()
