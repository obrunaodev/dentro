"""Prepare bounded derived OCR evidence without replacing native words or approving text."""
import hashlib
import io
import json
import math
from pathlib import Path
import tempfile
import time

from PIL import Image, ImageDraw
from rebuild.native.adapter import MAX_PDF_BYTES, MAX_PAGES, NativeExtractionError, _page_count, _run
from rebuild.native.ocr import DPI, _tools, _geometry, _crop, _render, _words, inspect_ocr

MAX_MASKS, MAX_PIXELS, MAX_WORDS = 256, 4000000, 4096
MAX_OUTPUT, MAX_TOKEN = 2 * 1024 * 1024, 512
MASK_POLICY = {'version': 1, 'fill': [255, 255, 255], 'rounding': 'ceil-floor-interior',
               'right_bottom': 'exclusive', 'render_scope': 'requested_crop'}


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _box(value):
    return (type(value) is list and len(value) == 4 and all(type(n) in (int, float) and math.isfinite(n) for n in value)
            and value[0] < value[2] and value[1] < value[3])


def _context(raw_pdf, page, native, refs):
    if (not isinstance(raw_pdf, bytes) or not 0 < len(raw_pdf) <= MAX_PDF_BYTES
            or not raw_pdf.startswith(b'%PDF-') or b'%%EOF' not in raw_pdf[-1024:]
            or type(page) is not int or not 1 <= page <= MAX_PAGES or type(native) is not dict
            or native.get('document_sha256') != _sha(raw_pdf) or native.get('page') != page or native.get('units') != 'pt'
            or type(native.get('words')) is not list or len(native['words']) > 100000
            or type(refs) is not list or len(refs) > MAX_MASKS
            or any(type(ref) is not int or not 0 <= ref < len(native['words']) for ref in refs)
            or refs != sorted(set(refs))):
        raise NativeExtractionError('Exact source/native page and unique supported word references required')
    for key in ('width', 'height'):
        if type(native.get(key)) not in (int, float) or not math.isfinite(native[key]) or native[key] <= 0:
            raise NativeExtractionError('Finite native page dimensions required')
    for index, word in enumerate(native['words']):
        if (type(word) is not dict or type(word.get('order')) is not int or word['order'] != index
                or not _box(word.get('bbox')) or not isinstance(word.get('text'), str) or not 0 < len(word['text']) <= 10000):
            raise NativeExtractionError('Bounded original native word geometry required')
    if len(_canonical(native)) > 8 * 1024 * 1024:
        raise NativeExtractionError('Native evidence exceeds its candidate bound')


def _mask(original, rendering, native, refs):
    scale = 72 / DPI
    cx0, cy0, cx1, cy1 = rendering['crop_pixels']
    masks, uncertainties = [], []
    try:
        with Image.open(io.BytesIO(original)) as source:
            derived = source.convert('RGB')
            draw = ImageDraw.Draw(derived)
            for ref in refs:
                bbox = native['words'][ref]['bbox']
                left, top = max(cx0, math.ceil(bbox[0] / scale)), max(cy0, math.ceil(bbox[1] / scale))
                right, bottom = min(cx1, math.floor(bbox[2] / scale)), min(cy1, math.floor(bbox[3] / scale))
                if left >= right or top >= bottom:
                    uncertainties.append({'native_word': ref, 'code': 'native_mask_empty_or_outside_crop'})
                    continue
                pixels = [left, top, right, bottom]
                draw.rectangle([left - cx0, top - cy0, right - cx0 - 1, bottom - cy0 - 1], fill=(255, 255, 255))
                masks.append({'native_word': ref, 'pixels': pixels, 'source_bbox': list(bbox)})
                # A native word box cannot prove exclusive ownership of the
                # underlying pixels; hidden vector/image overlap remains a gap.
                uncertainties.append({'native_word': ref, 'pixels': pixels, 'code': 'non_native_overlap_under_mask_unresolved'})
            output = io.BytesIO()
            derived.save(output, format='PNG')
    except (OSError, Image.DecompressionBombError) as error:
        raise NativeExtractionError('Original crop could not be decoded for derivation') from error
    raw = output.getvalue()
    if not 0 < len(raw) <= MAX_OUTPUT:
        raise NativeExtractionError('Derived PNG byte bound exceeded')
    return raw, {**MASK_POLICY, 'masks': masks, 'uncertainties': uncertainties}


def _overlaps(words, native, rendering):
    crop = rendering['crop_pdf_points']
    def intersects(a, b):
        return max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])
    nearby = [word for word in native['words'] if intersects(word['bbox'], crop)]
    if len(nearby) > 1024 or len(nearby) * len(words) > 2000000:
        raise NativeExtractionError('Native/OCR overlap comparison bound exceeded')
    result = []
    for word in words:
        refs = [item['order'] for item in nearby if intersects(word['bbox'], item['bbox'])]
        if refs:
            result.append({'word': word['order'], 'native_words': refs[:32], 'native_overlap_count': len(refs),
                           'reason': 'original_native_geometry_overlap'})
    return result


def _retain_words(words):
    retained, source_orders, pending = [], [], []
    for word in words:
        raw = word['text'].encode('utf-8')
        if len(raw) > MAX_TOKEN:
            pending.append({'source_order': word['order'], 'bbox': list(word['bbox']), 'confidence': word['confidence'],
                            'text_bytes': len(raw), 'text_sha256': _sha(raw), 'reason': 'ocr_token_byte_budget'})
        else:
            source_orders.append(word['order'])
            retained.append({**word, 'order': len(retained)})
    return retained, source_orders, pending


def ocr_uncovered(raw_pdf, page, native, supported_word_refs, crop):
    """OCR one explicit derived crop with source/mask provenance and no approval decision."""
    _context(raw_pdf, page, native, supported_word_refs)
    if crop is None:
        raise NativeExtractionError('Explicit unresolved PDF-point crop required')
    deadline = time.monotonic() + 90
    profile = inspect_ocr()
    tools, versions = _tools(deadline)
    if versions != profile['tool_versions']:
        raise NativeExtractionError('OCR tool identity changed during recovery')
    with tempfile.TemporaryDirectory(prefix='dentro-uncovered-') as folder:
        source = Path(folder) / 'source.pdf'
        source.write_bytes(raw_pdf)
        if page > _page_count(source, tools['pdfinfo'], deadline):
            raise NativeExtractionError('Uncovered page exceeds document page count')
        width, height = _geometry(source, page, tools['pdfinfo'], deadline)
        if abs(width - native['width']) > .001 or abs(height - native['height']) > .001:
            raise NativeExtractionError('Native and original-render page dimensions differ')
        requested = _crop(crop, width, height)
        scale = 72 / DPI
        pixels = [math.floor(n / scale) if index < 2 else math.ceil(n / scale) for index, n in enumerate(requested)]
        if (pixels[2] - pixels[0]) * (pixels[3] - pixels[1]) > MAX_PIXELS:
            raise NativeExtractionError('Uncovered crop pixel bound exceeded')
        original, rendering, sx, sy = _render(source, page, (width, height), requested, tools, min(deadline, time.monotonic() + 45))
        if len(original) > MAX_OUTPUT:
            raise NativeExtractionError('Original crop PNG byte bound exceeded')
        derived, derivation = _mask(original, rendering, native, supported_word_refs)
        path = Path(folder) / 'derived.png'
        path.write_bytes(derived)
        output, _ = _run([tools['tesseract'], str(path), 'stdout', '-l', 'por+eng', '--psm', '3', 'tsv'], min(deadline, time.monotonic() + 45), MAX_OUTPUT)
        words, issues = _words(output, rendering, sx, sy)
    if len(words) > MAX_WORDS:
        raise NativeExtractionError('Uncovered OCR word count bound exceeded')
    words, source_orders, pending = _retain_words(words)
    if pending:issues.append({'code': 'ocr_token_byte_budget', 'held_count': len(pending)})
    if not words and pending:issues.append({'code': 'ocr_retained_text_empty'})
    overlaps = _overlaps(words, native, rendering)
    if any(word['bbox'][0] < 0 or word['bbox'][1] < 0 or word['bbox'][2] > width or word['bbox'][3] > height for word in words):
        issues.append({'code': 'ocr_word_bbox_outside_page'})
    if overlaps:issues.append({'code': 'ocr_native_overlap_pending'})
    issues.append({'code': 'uncovered_content_and_mask_overlap_not_approved'})
    candidate = {'document_sha256': _sha(raw_pdf), 'page': page, 'width': width, 'height': height, 'units': 'pt',
        'requested_crop': requested, 'rendering': rendering, 'native_candidate_sha256': _sha(_canonical(native)),
        'original_render_sha256': _sha(original), 'render_sha256': _sha(derived), 'derivation': derivation,
        'ocr_profile': profile, 'configuration': {'dpi': DPI, 'mask_policy_version': 1, 'max_words': MAX_WORDS,
            'max_token_bytes': MAX_TOKEN, 'max_crop_pixels': MAX_PIXELS, 'token_policy_version': 2,
            'ocr_profile_sha256': _sha(_canonical(profile))},
        'method': {'name': 'tesseract-tsv-native-masked', 'version': versions['tesseract']},
        'ocr_output_sha256': _sha(output), 'words': words, 'word_source_orders': source_orders,
        'pending_token_refs': pending, 'overlap_word_refs': overlaps,
        'issues': issues, 'state': 'ocr_candidate' if words else 'unresolved'}
    if len(_canonical(candidate)) > MAX_OUTPUT:
        raise NativeExtractionError('Uncovered candidate JSON bound exceeded')
    if time.monotonic() > deadline:
        raise NativeExtractionError('Uncovered recovery deadline exceeded')
    return candidate
