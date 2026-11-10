"""Select the next finite PDF stage from shared page evidence, never a whole-file retry."""
import json
import time

from .document_quality import POLICY_VERSION
from .pdf_text import ExtractionError
from .page_validation_readers import required_policy, selected_pages


def page_plan(db, digest, semantic_pages=()):
    """Prefer unseen native pages, then repair only rejected pages with layout and OCR."""
    if not isinstance(digest, str) or len(digest) != 64 or not isinstance(semantic_pages, (list, tuple)) or len(semantic_pages) > 8:
        raise ValueError('Invalid PDF page-plan input')
    if any(type(page) is not int or page < 1 for page in semantic_pages):
        raise ValueError('Invalid PDF page-plan digest')
    meta = db.execute('SELECT total_pages FROM ingestion_pdf_metadata WHERE digest=? AND policy_version=?',
                      (digest, POLICY_VERSION)).fetchone()
    if meta is None:
        return {'stage': 'preview', 'first': 1, 'count': 1}
    total = meta['total_pages']
    if type(total) is not int or not 1 <= total <= 10000:
        raise ExtractionError('Invalid physical page count')
    rows = db.execute('''SELECT page,stage,validation FROM document_page_versions
        WHERE digest=? AND policy_version=? ORDER BY page,stage''', (digest, POLICY_VERSION)).fetchall()
    policy = required_policy(db, digest)
    decisions = selected_pages(db,digest,policy,1,total) if policy is not None else None
    pages = {}
    for row in rows:
        check = json.loads(row['validation'])
        if (not 1 <= row['page'] <= total or row['stage'] not in ('native', 'layout', 'ocr', 'vision')
                or type(check.get('accepted')) is not bool):
            raise ExtractionError('Invalid shared page validation')
        pages.setdefault(row['page'], {})[row['stage']] = check['accepted'] if decisions is None else False
    validated = set()
    pending = set()
    if decisions is not None:
        for number, decision in decisions.items():
            if not 1 <= number <= total:
                raise ExtractionError('Validated page exceeds physical page count')
            if decision['state'] == 'accepted':
                if 'document_bounds' in decision and decision['document_bounds']['total_pages'] != total:
                    raise ExtractionError('Physical page count conflicts with validated document')
                pages.setdefault(number,{})[decision['stage']] = True
                if number not in semantic_pages or decision['stage']!='native':
                    validated.add(number)
        # A finished independent check can fail corroboration; another extraction stage may repair it.
        pending = {number for number in pages if decisions.get(number,{'state':'missing'})['state']=='missing'
                   or decisions[number]['state']=='unresolved' and decisions[number]['reason']!='independent_ocr_not_verified'}
        from .page_validation_ingress import pending_page_candidates
        pending.update(pending_page_candidates(db,digest,policy)-validated)
        validated.difference_update(pending)
        for number in pending:
            pages[number]={stage:False for stage in pages.get(number,{})}
    for stage, limit in (('native', 8), ('layout', 2), ('ocr', 2)):
        needed = [number for number in range(1, total + 1) if number not in validated and (number not in pending or stage=='native' and 'native' not in pages.get(number,{})) and stage not in pages.get(number, {})
                  and (stage == 'native' or stage == 'layout' and number in semantic_pages or not any(pages.get(number, {}).values()))]
        if stage == 'layout' and any(number in semantic_pages for number in needed):
            needed = [number for number in needed if number in semantic_pages]
        if needed:
            first = needed[0]
            count = next((offset for offset in range(1, limit) if first + offset not in needed), limit)
            return {'stage': stage, 'first': first, 'count': count, 'total_pages': total}
    unresolved = [number for number in range(1, total + 1) if not any(pages.get(number, {}).values())]
    result = {'stage': 'waiting' if unresolved else 'complete', 'total_pages': total,
              'accepted_pages': total - len(unresolved), 'unresolved_pages': unresolved}
    if policy is not None:
        result['validation_policy_id'] = policy
        if pending:
            result['reason'] = 'waiting_page_validation'
    return result


def retain_page_batch(db, digest, stage, batch):
    """Retain validated stage pages only within the caller's fenced checkpoint transaction."""
    if stage not in ('preview', 'native', 'layout', 'ocr') or not isinstance(batch, dict):
        raise ValueError('Invalid PDF stage checkpoint')
    meta = db.execute('SELECT total_pages FROM ingestion_pdf_metadata WHERE digest=? AND policy_version=?',
                      (digest, POLICY_VERSION)).fetchone()
    if meta is not None and meta['total_pages'] != batch['total_pages']:
        raise ExtractionError('Physical page count conflicts with immutable PDF evidence')
    db.execute('INSERT INTO ingestion_pdf_metadata VALUES (?,?,?) ON CONFLICT DO NOTHING',
               (digest, POLICY_VERSION, batch['total_pages']))
    for page in batch['pages']:
        check = page['validation']
        db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?) ON CONFLICT DO NOTHING',
            (digest, page['page'], 'native' if stage == 'preview' else stage, POLICY_VERSION,
             json.dumps({key: value for key, value in page.items() if key != 'validation'}, ensure_ascii=False),
             json.dumps(check), int(time.time())))


def native_originals(db, digest, first, count):
    """Load only the native pages needed to independently validate a repair batch."""
    if not isinstance(digest, str) or type(first) is not int or first < 1 or type(count) is not int or not 1 <= count <= 2:
        raise ValueError('Invalid repair validation range')
    rows = db.execute('''SELECT page,payload FROM document_page_versions WHERE digest=? AND policy_version=?
        AND stage='native' AND page>=? AND page<? ORDER BY page''', (digest, POLICY_VERSION, first, first + count)).fetchall()
    return {row['page']: json.loads(row['payload']) for row in rows}
