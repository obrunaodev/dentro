"""Reuse validated public page evidence without repeating native extraction per act."""
import json
import time

from .document_quality import POLICY_VERSION
from .ingestion_pdf import archived_pdf_path, native_batch
from .pdf_text import ExtractionError
from .page_validation_readers import required_policy, selected_pages, resolved_page


def obtain_native_batch(repo, document, first, count, timeout, reader=None):
    """Fill one contiguous page batch, extracting only its first missing run."""
    if type(first) is not int or first < 1 or type(count) is not int or not 1 <= count <= 8:
        raise ValueError('Invalid shared native page batch')
    with repo.connection() as db:
        meta = db.execute('SELECT total_pages FROM ingestion_pdf_metadata WHERE digest=? AND policy_version=?',
                          (document['sha256'], POLICY_VERSION)).fetchone()
        rows = db.execute('''SELECT page,stage,payload,validation FROM document_page_versions
            WHERE digest=? AND policy_version=? AND page>=? AND page<? ORDER BY page,
            CASE stage WHEN 'native' THEN 0 WHEN 'layout' THEN 1 WHEN 'ocr' THEN 2 ELSE 3 END''',
            (document['sha256'], POLICY_VERSION, first, first + count)).fetchall()
        policy = required_policy(db, document['sha256'])
        decisions = selected_pages(db, document['sha256'], policy, first, count) if policy is not None else None
    cached = _decision_cache(rows,decisions)
    total = meta['total_pages'] if meta is not None else None
    if total is not None and decisions is not None:
        for decision in decisions.values():
            if decision['state'] == 'accepted' and 'document_bounds' in decision and decision['document_bounds']['total_pages'] != total:
                raise ExtractionError('Physical page count conflicts with validated document')
    end = min(first + count, total + 1) if total is not None else first + count
    missing = next((number for number in range(first, end) if number not in cached), None)
    new, timed_out = [], False
    if total is None or missing is not None:
        missing = first if total is None or missing is None else missing
        stop = next((number for number in range(missing + 1, end) if number in cached), end)
        extract = native_batch if reader is None else reader
        batch = extract(archived_pdf_path(document), first=missing, count=stop - missing, timeout=timeout)
        if total is not None and total != batch['total_pages']:
            raise ExtractionError('Cached physical page count conflicts with immutable bytes')
        total, new, timed_out = batch['total_pages'], batch['pages'], batch['timed_out']
        cached.update({page['page']: page if decisions is None else
            {**page,'validation':{'accepted':False,'reason':'validation_decision_missing'}} for page in new
            if decisions is None or decisions.get(page['page'],{}).get('state') != 'accepted'})
    pages = []
    for number in range(first, min(first + count, total + 1)):
        if number not in cached:
            break
        pages.append(cached[number])
    following = first + len(pages)
    return {'pages': pages, 'new_pages': new, 'total_pages': total,
            'next_page': following if following <= total else None, 'timed_out': timed_out,
            'validation_policy_id': policy}


def _decision_cache(rows, decisions):
    cached = _cached_pages(rows)
    if decisions is not None:
        for page in cached.values():
            page['validation'] = {'accepted':False,'reason':'validation_decision_missing'}
        for number, decision in decisions.items():
            if decision['state'] == 'accepted':
                cached[number] = resolved_page(decision)
            elif number in cached:
                cached[number]['validation'] = {'accepted':False,'reason':decision['reason']}
    return cached


def _cached_pages(rows):
    pages = {}
    for row in rows:
        page, check = json.loads(row['payload']), json.loads(row['validation'])
        if (page.get('page') != row['page'] or not isinstance(page.get('text'), str)
                or type(check.get('accepted')) is not bool):
            raise ExtractionError('Invalid shared page cache')
        previous = pages.get(row['page'])
        if previous is None or not previous['validation']['accepted'] and check['accepted']:
            pages[row['page']] = {**page, 'validation': {**check, 'policy_mode':'legacy-unverified-v1'}, '_page_stage': row['stage']}
    return pages


def retain_native_batch(db, digest, result):
    """Persist reusable pages inside the caller's fenced result transaction."""
    db.execute('INSERT INTO ingestion_pdf_metadata VALUES (?,?,?) ON CONFLICT DO NOTHING',
               (digest, POLICY_VERSION, result['total_pages']))
    for page in result['new_pages']:
        db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?) ON CONFLICT DO NOTHING',
            (digest, page['page'], 'native', POLICY_VERSION,
             json.dumps({key: value for key, value in page.items() if key != 'validation'}, ensure_ascii=False),
             json.dumps(page['validation']), int(time.time())))
