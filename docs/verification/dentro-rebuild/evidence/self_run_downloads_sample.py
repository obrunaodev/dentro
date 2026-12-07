"""Read-only check of inventory downloads: re-read each acquired object from storage for the given contests."""
import collections, json, sys
from rebuild.listings import runner

storage = runner.configured_public_storage()
with runner.connect() as connection:
    for contest in sys.argv[1:]:
        generation, = connection.execute('SELECT generation FROM public.dentro_iaia_dossier_queue WHERE contest_id=%s',
                                         (contest,)).fetchone()
        proof, = connection.execute('''SELECT proof FROM public.dentro_iaia_dossier_event_resolution
            WHERE contest_id=%s AND generation=%s ORDER BY attempt DESC LIMIT 1''', (contest, generation)).fetchone()
        scans = connection.execute('''SELECT observation,state FROM public.dentro_iaia_dossier_inventory_scan
            WHERE contest_id=%s AND generation=%s ORDER BY observation''', (contest, generation)).fetchall()
        items = connection.execute('''SELECT tab,ordinal,source_url,state,content_digest,result,listing
            FROM public.dentro_iaia_dossier_inventory_attachment WHERE contest_id=%s AND generation=%s
            ORDER BY tab,page,ordinal''', (contest, generation)).fetchall()
        checked, problems = 0, []
        for tab, ordinal, url, state, checksum, result, listing in items:
            if state != 'acquired':
                problems.append([tab, ordinal, state, (result or listing or {}).get('issue'), url])
                continue
            raw = storage.read(checksum.strip())
            if raw is None or len(raw) != result['bytes'] or not raw.startswith(b'%PDF-') or b'%%EOF' not in raw[-2048:]:
                problems.append([tab, ordinal, 'stored_object_mismatch', url])
            checked += 1
        gazette = [row for row in items if row[2] and proof.get('opening', {}).get('gazette') == row[2]]
        print(json.dumps({'contest': contest, 'generation': generation, 'event': proof['event']['url'],
                          'scans': scans, 'states': collections.Counter(row[3] for row in items),
                          'verified_from_storage': checked, 'problems': problems,
                          'final_hosts': sorted({(row[5] or {}).get('final_url', '').split('/')[2]
                                                 for row in items if row[3] == 'acquired'}),
                          'proof_keys': sorted(proof), 'source_sha256': proof.get('source_sha256'),
                          'approved_row': [[row[2], row[3], row[4]] for row in gazette]},
                         default=str, ensure_ascii=False), flush=True)
    connection.rollback()
