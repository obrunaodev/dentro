"""Recheck retained institutional pages when matching gazette evidence arrives later."""
import json
import time

from collectors.archive import read_public_archive
from .ingestion_organizer_gazette import inspection_gazette_reference
from .ingestion_record_context import evidence_context, require_record_context
from .ingestion_routes import RouteChanged, capture_routes
from .ingestion_storage import encode, identifier, identity, transaction
from .job_queue import JobQueue


def dispatch_gazette_page_rechecks(repo, sources, limit=100):
    """Re-evaluate bounded incomplete pages without downloading them again."""
    if not isinstance(sources, (set, list, tuple)) or type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('Invalid gazette page recheck scope')
    sources = sorted({identifier(source) for source in sources})
    jobs, remaining = [], limit
    for offset in range(0, len(sources), 500):
        batch = sources[offset:offset + 500]
        with transaction(repo) as db:
            db.execute("INSERT INTO ingestion_repair_cursors VALUES ('organizer_gazette_recheck','[\"\",\"\"]',0) ON CONFLICT DO NOTHING")
            suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
            cursor = json.loads(db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='organizer_gazette_recheck'" + suffix).fetchone()[0])
            slots = ','.join('?' for _ in batch)
            query = '''SELECT e.source_id,e.record_key,e.record_revision,e.state,e.payload FROM ingestion_inspection_evidence e
                JOIN discovery_records record ON record.source_id=e.source_id AND record.record_key=e.record_key
                AND record.revision=e.record_revision WHERE e.state IN ('incomplete','verified') AND e.source_id IN (''' + slots + ''')
                AND (e.source_id>? OR e.source_id=? AND e.record_key>?) AND e.payload LIKE ?
                ORDER BY e.source_id,e.record_key LIMIT ?'''
            rows = db.execute(query, (*batch, cursor[0], cursor[0], cursor[1], '%\"links\"%', remaining)).fetchall()
            if not rows and cursor != ['', '']:
                rows = db.execute(query, (*batch, '', '', '', '%\"links\"%', remaining)).fetchall()
            db.execute("UPDATE ingestion_repair_cursors SET cursor=?,updated_at=? WHERE kind='organizer_gazette_recheck'",
                       (json.dumps([rows[-1]['source_id'], rows[-1]['record_key']] if rows else ['', '']), int(time.time())))
        for row in rows:
            try:
                job = _recheck(repo, dict(row))
            except (RouteChanged, ValueError, OSError):
                continue
            if job is not None:
                jobs.append(job)
        remaining -= len(rows)
        if remaining == 0:
            break
    return jobs


def _recheck(repo, row):
    context = evidence_context(repo, row['source_id'], row['record_key'], row['record_revision'])
    payload = json.loads(row['payload'])
    if row['state'] == 'verified' and 'gazette_reference' not in payload:
        return None
    links = payload.get('links')
    if not isinstance(links, list):
        return None
    legacy = not any(isinstance(link, dict) and 'paragraph_context' in link for link in links)
    replay = None
    if legacy:
        from collectors.banks import normalized
        if not isinstance(payload.get('text'), str):
            return None
        text = normalized(payload['text'])
        if 'diario oficial' not in text or not any(word in text for word in ('banca', 'organizadora', 'executora')):
            return None
        replay = _replay(payload, legacy=True)
        links = replay['links']
    with transaction(repo) as db:
        require_record_context(db, context)
        reference = inspection_gazette_reference(db, context, links)
    if reference is None or reference == payload.get('gazette_reference'):
        return None
    if replay is None:
        replay = _replay(payload, legacy=False)
    with transaction(repo) as db:
        fence = capture_routes(db, ['shared-resources', 'source:' + row['source_id']], 'v2')
        require_record_context(db, context)
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        current = db.execute('''SELECT state,payload FROM ingestion_inspection_evidence WHERE source_id=?
            AND record_key=? AND record_revision=?''' + suffix,
            (row['source_id'], row['record_key'], row['record_revision'])).fetchone()
        if current is None or current['state'] != row['state'] or current['payload'] != row['payload']:
            return None
        if inspection_gazette_reference(db, context, replay['links']) != reference:
            raise RouteChanged('Gazette edition changed while rechecking the institutional page')
        updated = {**payload, 'links': replay['links'], 'reason': None, 'gazette_reference': reference}
        task = {'source_id': row['source_id'], 'record_key': row['record_key'],
                'record_revision': row['record_revision'], '_ingestion_fence': fence}
        key = 'gazette_page_admission:' + identity({'task': task, 'reference': reference})
        job = JobQueue(repo).enqueue('ingestion_admission', key, task, transaction=db)
        if job is None:
            return None
        db.execute("UPDATE ingestion_inspection_evidence SET state='verified',payload=?,updated_at=? WHERE source_id=? AND record_key=? AND record_revision=?",
                   (encode(updated), int(time.time()), row['source_id'], row['record_key'], row['record_revision']))
        db.execute("UPDATE discovery_records SET outcome='needs_inspection' WHERE source_id=? AND record_key=? AND revision=?",
                   (row['source_id'], row['record_key'], row['record_revision']))
        return job


def _replay(payload, legacy):
    _, body = read_public_archive(payload['archive_key'], payload['sha256'], 10 * 1024 * 1024)
    from .ingestion_inspection_cpu import inspect_page
    replay = inspect_page(body, payload['url'], payload['selector'], payload['encoding_evidence'])
    old_links = [{key: value for key, value in link.items() if key != 'paragraph_context'} for link in replay['links']]
    expected = old_links if legacy else replay['links']
    if (expected != payload['links']
            or any(replay[name] != payload[name] for name in ('text', 'headings', 'encoding_evidence'))):
        raise ValueError('Archived institutional inspection no longer matches its retained result')
    return replay
