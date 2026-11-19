"""Identify and validate the bounded OCR word regions on an exact dossier page."""
import unicodedata

from rebuild.institutions.source import canonical, digest
from rebuild.listings.dossier_extraction_page import _context, _overlap, extract_pdf_page
from rebuild.listings.dossier_table_rows import certify_table_rows
from rebuild.native.adapter import NativeExtractionError
from rebuild.native.ocr import ocr_document_page
from rebuild.repair.scan_policy import decide as observe_ocr

MAX_REGIONS = 64


def page_regions(worker, task, evidence):
    """Reproduce the original CPU evidence and its ordered unread regions."""
    _, unit, form, size, count, _ = task
    worker.open(task[0], form, size)
    document = worker.document
    if form != 'pdf' or document.page_count != count:
        raise NativeExtractionError('Vision source is not the recorded physical PDF')
    regions = {}
    current = extract_pdf_page(document, unit, worker.page_images(unit), repair=regions)
    fingerprint = (current.decision, current.method, current.version, current.issue, current.text)
    if current.state != 'vision_pending' or fingerprint != evidence:
        raise NativeExtractionError('Current CPU evidence does not match the unresolved checkpoint')
    if not regions.get('unread'):
        raise NativeExtractionError('No bounded unread OCR geometry on the exact page')
    if len(regions['unread']) > MAX_REGIONS:
        raise NativeExtractionError(f'Unread region count exceeds the per-page limit of {MAX_REGIONS}')
    return regions


def _literal(text):
    return unicodedata.normalize('NFC', text.strip())


def _crop(word, width, height):
    x0, y0, x1, y1 = word['bbox']
    return max(0., x0 - 2), max(0., y0 - 2), min(width, x1 + 2), min(height, y1 + 2)


def _same_word_area(original, focused):
    # A cropped line can intersect a merged OCR box without reading the other line.
    width = max(0, min(original[2], focused[2]) - max(original[0], focused[0]))
    height = max(0, min(original[3], focused[3]) - max(original[1], focused[1]))
    minimum = .75 * max((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in (original, focused))
    return width * height >= minimum


def focused_literal(document, page, regions, word):
    """Try a second deterministic recognition pass over the exact word before using Qwen."""
    crop = _crop(word, *regions['dimensions'])
    try:
        candidate = ocr_document_page(document, page, crop, focused=True)
        runtime = {key: candidate[key] for key in ('tool_versions', 'configuration')}
        observe_ocr(candidate, _context(document), page, crop, runtime, native_dimensions=regions['dimensions'])
    except (OSError, ValueError) as error:
        return {'issue': str(error)[:240]}
    receipt = {'crop': crop, 'render_sha256': candidate['render_sha256'],
               'candidate_sha256': digest(canonical(candidate)), 'tool_versions': candidate['tool_versions'],
               'configuration': candidate['configuration']}
    if candidate['state'] != 'ocr_candidate' or len(candidate['words']) != 1:
        return receipt | {'issue': 'focused_ocr_did_not_read_one_word'}
    focused = candidate['words'][0]
    text = _literal(focused['text'])
    receipt |= {'bbox': focused['bbox'], 'engine_confidence': focused['confidence']}
    if (not text or len(text.encode()) > 512 or any(ord(char) < 32 or char == '\ufffd' for char in text)
            or len(text.split()) != 1 or not _same_word_area(word['bbox'], focused['bbox'])
            or any(_overlap(focused['bbox'], other['bbox']) for other in regions['native'])
            or any(other['order'] != word['order'] and _overlap(focused['bbox'], other['bbox'])
                   for other in regions['words'])):
        return receipt | {'issue': 'focused_word_literal_or_geometry_differs'}
    return receipt | {'literal': text}


def validate_region(word, focused, observation=None):
    """Accept exact geometry-bound agreement between separately produced observations."""
    literal = focused.get('literal')
    if literal is None or focused['engine_confidence'] < 50:
        return {'state': 'unresolved', 'issue': 'usable_focused_cpu_literal_absent'}
    if observation is None:
        if literal == _literal(word['text']):
            return {'state': 'validated', 'method': 'page-and-focused-ocr', 'literal': literal}
        return {'state': 'unresolved', 'issue': 'page_and_focused_cpu_literals_differ'}
    text = observation.get('transcript')
    if observation['state'] == 'transcribed' and text is not None and _literal(text) == literal:
        return {'state': 'validated', 'method': 'focused-ocr-and-qwen', 'literal': literal}
    return {'state': 'unresolved', 'issue': 'qwen_and_focused_cpu_literals_differ'}


def repair_table_rows(document, page, regions, word):
    """Collect raster and OCR evidence for printed rows in a possible merged box."""
    try:
        width, height = regions['dimensions']
        result = certify_table_rows(document, page, regions, word, _crop(word, width, height))
        if result is not None and result.get('issue') not in (
                'row_ink_reaches_top_or_bottom', 'row_ink_reaches_left_or_right'):
            return result
        x0, y0, x1, y1 = word['bbox']
        context = max(0., x0 - 4), max(0., y0 - 6), min(width, x1 + 4), min(height, y1 + 6)
        expanded = certify_table_rows(document, page, regions, word, context)
        if expanded is None or result is None:
            return result if expanded is None else expanded
        return expanded | {'original_crop_observation': result}
    except (OSError, ValueError) as error:
        return {'issue': 'table_row_observation_unavailable', 'detail': str(error)[:240]}


def audit_table_rows(worker, task, evidence):
    """Check every unread region on an exact page without model calls or writes."""
    regions = page_regions(worker, task, evidence)
    receipts = [inspect_region(worker.document, task[1], regions, word) for word in regions['unread']]
    text = complete_text(regions, receipts, evidence[4])
    return {'source_ocr_sha256': evidence[0]['ocr_candidate_sha256'], 'regions': receipts,
            'state': 'validated' if text is not None else 'pending', 'text': text}


def inspect_region(document, page, regions, word, *, recognize=focused_literal):
    """Try independently bounded rows before checking the original box as a word."""
    table = repair_table_rows(document, page, regions, word)
    receipt = {'order': word['order'], 'bbox': word['bbox'], 'engine_confidence': word['confidence']}
    if table is None:
        focused = recognize(document, page, regions, word)
        return receipt | {'focused_cpu': focused, 'validation': validate_region(word, focused)}
    validation = {'state': 'unresolved', 'issue': table.get('issue')}
    if 'literal' in table:
        validation = {'state': 'validated', 'method': 'bounded-table-rows', 'literal': table['literal']}
    return receipt | {'table_rows': table, 'focused_cpu': {'issue': 'merged_word_box'}, 'validation': validation}


def complete_text(regions, receipts, native):
    """Rebuild page text in existing OCR order only after every gap validates."""
    unread = [word['order'] for word in regions['unread']]
    if ([item['order'] for item in receipts] != unread
            or any(item['validation']['state'] != 'validated' for item in receipts)):
        return None
    replacements = {item['order']: item['validation']['literal'] for item in receipts}
    text = ' '.join(replacements.get(word['order'], word['text']) for word in regions['words'])
    if native:
        text = native + '\n\n' + text
    return text if 0 < len(text.encode()) <= 1024 * 1024 else None
