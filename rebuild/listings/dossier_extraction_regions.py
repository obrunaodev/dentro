"""Identify and validate the bounded OCR word regions on an exact dossier page."""
import unicodedata

from rebuild.institutions.source import canonical, digest
from rebuild.listings.dossier_extraction_page import _context, _overlap, extract_pdf_page
from rebuild.listings.dossier_table_cells import TableCellRaster
from rebuild.listings.dossier_table_rows import certify_table_rows
from rebuild.native.adapter import NativeExtractionError
from rebuild.native.ocr import ocr_document_page
from rebuild.repair.scan_policy import decide as observe_ocr

MAX_REGIONS = 64
_CLIPPED_ROWS = ('row_ink_reaches_top_or_bottom', 'row_ink_reaches_left_or_right')
_MAX_CELL_PROOF_BYTES = 512 * 1024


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
        if result is not None and result.get('issue') not in _CLIPPED_ROWS:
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
    return _assemble_text(regions, replacements, native)


def _assemble_text(regions, replacements, native):
    words = (replacements.get(word['order'], word['text']) for word in regions['words'])
    text = ' '.join(word for word in words if word is not None)
    if native:
        text = native + '\n\n' + text
    return text if 0 < len(text.encode()) <= 1024 * 1024 else None


def audit_table_cells(worker, task, evidence, previous, *, deadline):
    """Replace full ruled cells atomically and retain the precise earlier review."""
    regions = page_regions(worker, task, evidence)
    original = previous.get('prior_region_run')
    revision = previous['policy_revision']
    source_sha256 = evidence[0]['ocr_candidate_sha256']
    baseline = original
    for prior_revision in range(revision - 1, 3, -1):
        if (not isinstance(baseline, dict) or baseline.get('policy_revision') != prior_revision
                or baseline.get('source_ocr_sha256') != source_sha256):
            raise NativeExtractionError('Saved independent replay differs from the exact cell checkpoint')
        baseline = baseline.get('prior_region_run')
    receipts = _cell_source_receipts(baseline, source_sha256, regions['unread'])
    targets = [word for word, receipt in zip(regions['unread'], receipts)
               if receipt['validation']['state'] == 'unresolved']
    cells = []
    if revision in (7, 8, 9):
        cells = _layout_repairs(worker.document, task[1], regions, evidence[0]['render_sha256'],
                                original, deadline=deadline, headers=revision == 9)
    elif targets:
        raster = TableCellRaster(worker.document, task[1], regions, evidence[0]['render_sha256'],
                                 deadline=deadline, independent=revision >= 5, exact_glyphs=revision == 6)
        for word in targets:
            attempt = raster.certify(word)
            cell = next((item for item in cells if item['evidence'] is attempt), None)
            if cell is None:
                cells.append({'target_orders': [word['order']], 'evidence': attempt})
            else:
                cell['target_orders'].append(word['order'])
    if len(canonical(cells)) > _MAX_CELL_PROOF_BYTES:
        results, replacements, issue = _cell_replacements(receipts, [])
        cells, issue = [], 'cell_proof_byte_budget_reached'
    else:
        results, replacements, issue = _cell_replacements(receipts, cells)
    text = _assemble_text(regions, replacements, evidence[4]) if issue is None else None
    if issue is None and text is None:
        issue = 'cell_replacement_text_outside_bounds'
    result = {'policy_revision': revision, 'method': 'table-cell-replay', 'prior_region_run': original,
              'prior_vision_attempts': previous['prior_vision_attempts'],
              'source_ocr_sha256': source_sha256, 'region_count': len(results), 'regions': results,
              'table_cells': cells, 'literal_verified': False,
              'state': 'validated' if text else 'unresolved', 'all_unread_regions_validated': text is not None}
    if issue:
        result['issue'] = issue
    return result, text


def _layout_repairs(document, page, regions, render_sha256, original, *, deadline, headers=False):
    from rebuild.listings.dossier_form_marks import certify_page_marks

    if [(item['order'], item['bbox']) for item in original['regions']] != [
            (word['order'], word['bbox']) for word in regions['unread']]:
        raise NativeExtractionError('Saved layout replay differs from the exact region plan')
    # Reuse earlier whole-cell proofs only within the unchanged OCR checkpoint.
    repairs = [group for group in original['table_cells'] if 'literal' in group['evidence']]
    covered = {word['order'] for group in repairs for word in group['evidence']['source_words']}
    held = {item['order'] for item in original['regions'] if item['validation']['state'] == 'unresolved'}
    words = [word for word in regions['unread'] if word['order'] in held]
    marks = certify_page_marks(document, page, regions, render_sha256, deadline=deadline)
    if headers:
        from rebuild.listings.dossier_header_artifacts import certify_header_artifacts

        artifacts = certify_header_artifacts(document, page, regions, render_sha256, deadline=deadline)
        for group in artifacts:
            orders = {member['order'] for member in group['evidence']['source_words']}
            if orders & held and not orders & covered:
                repairs.append(group)
                covered.update(orders)
    for word in words:
        order = word['order']
        if order in marks and order not in covered:
            proof = marks[order]
            members = proof.get('source_words', [word])
            orders = {member['order'] for member in members}
            if order in orders and not orders & covered:
                repairs.append({'target_orders': [order], 'evidence': proof | {'source_words': members}})
                covered.update(orders)
    remaining = [word for word in words if word['order'] not in covered]
    if not remaining:
        return repairs
    raster = TableCellRaster(document, page, regions, render_sha256, deadline=deadline, independent=True,
                             raw_numbers=headers)
    for word in remaining:
        if word['order'] in covered:
            continue
        attempt = raster.certify_layout(word)
        cached = next((group for group in repairs if group['evidence'] is attempt), None)
        if cached is not None:
            cached['target_orders'].append(word['order'])
            continue
        if 'literal' in attempt:
            orders = {item['order'] for item in attempt['source_words']}
            if orders & covered:
                attempt = {'issue': 'layout_replacement_overlaps_a_prior_proof'}
            else:
                covered.update(orders)
        repairs.append({'target_orders': [word['order']], 'evidence': attempt})
    return repairs


def _cell_source_receipts(original, source_sha256, unread):
    message = 'Saved cell replay differs from the exact unread region plan'
    if not isinstance(original, dict) or original.get('source_ocr_sha256') != source_sha256:
        raise NativeExtractionError(message)
    receipts = original.get('regions')
    if not isinstance(receipts, list) or len(receipts) != len(unread):
        raise NativeExtractionError(message)
    for receipt, word in zip(receipts, unread):
        if (not isinstance(receipt, dict) or receipt.get('order') != word['order']
                or receipt.get('bbox') != word['bbox'] or not isinstance(receipt.get('validation'), dict)):
            raise NativeExtractionError(message)
        validation = receipt['validation']
        if (validation.get('state') not in ('validated', 'unresolved')
                or validation['state'] == 'validated' and not isinstance(validation.get('literal'), str)):
            raise NativeExtractionError(message)
    return receipts


def _cell_replacements(receipts, cells):
    receipts = [{key: item[key] for key in ('order', 'bbox', 'validation')} for item in receipts]
    replacements, repaired = {}, {}
    for index, cell in enumerate(cells):
        evidence = cell['evidence']
        if 'literal' not in evidence:
            continue
        orders = [word['order'] for word in evidence['source_words']]
        if any(order in replacements for order in orders):
            return receipts, {}, 'cell_replacements_overlap'
        replacements.update(dict.fromkeys(orders))
        replacements[orders[0]] = evidence['literal']
        repaired.update(dict.fromkeys(orders, index))
    results, missing = [], False
    for receipt in receipts:
        order = receipt['order']
        if order in repaired:
            index = repaired[order]
            method = cells[index]['evidence'].get('method', 'bounded-table-cell')
            results.append(receipt | {'table_cell': index, 'validation': {
                'state': 'validated', 'method': method}})
        else:
            results.append(receipt)
            if receipt['validation']['state'] == 'validated':
                replacements[order] = receipt['validation']['literal']
            else:
                missing = True
    return results, replacements, 'unresolved_regions_remain' if missing else None
