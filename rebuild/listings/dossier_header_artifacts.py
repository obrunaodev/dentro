"""Verify OCR exclusions against publisher-marked pagination images."""
from dataclasses import replace
import json
from math import ceil, floor
from pathlib import Path
import sys
import tempfile
import time

from PIL import ImageChops

from rebuild.institutions.source import digest
from rebuild.listings.dossier_form_marks import _geometry, _read_raster
from rebuild.listings.dossier_extraction_page import _overlap
from rebuild.native.adapter import NativeExtractionError, _run
from rebuild.native.ocr import DPI, render_ocr_region


def _pixel_clip(placement, size):
    scale = DPI / 72
    # Poppler and Tesseract can round the same PDF edge in opposite directions.
    left, top, right, bottom = [float(edge) * scale for edge in placement]
    return (max(0, floor(left) - 1), max(0, floor(top) - 1),
            min(size[0], ceil(right) + 1), min(size[1], ceil(bottom) + 1))


def _isolated_changes(source, comparison, draws):
    changes = ImageChops.difference(source, comparison)
    isolated = []
    for draw in draws:
        box = _pixel_clip(draw['placement'], source.size)
        if any(_overlap(box, other) for other in isolated):
            return None
        isolated.append(box)
    if any(comparison.crop(box).getextrema() != ((255, 255),) * 3 for box in isolated):
        return None
    for box in isolated:
        changes.paste((0, 0, 0), box)
    if changes.getbbox() is None:
        return isolated
    return None


def _artifact_words(image, box, regions, unread):
    if any(_overlap(box, _geometry(word, image.size)) for word in regions['native']):
        return None
    members = []
    for word in regions['words']:
        left, top, right, bottom = bounds = _geometry(word, image.size)
        if not _overlap(box, bounds):
            continue
        if (not (box[0] <= left < right <= box[2] and box[1] <= top < bottom <= box[3])
                or image.crop(bounds).getextrema() == ((255, 255),) * 3):
            return None
        members.append(word)
    targets = [word['order'] for word in members if word['order'] in unread]
    return (targets, members) if targets else None


def certify_header_artifacts(document, page, regions, source_render_sha256, *, deadline=None):
    """Return source-bound exclusions with all associated OCR words and held orders."""
    # The ordinary text replay already rejects PDFs whose native geometry could not be qualified.
    if not regions['native'] or not any(word['bbox'][1] < regions['dimensions'][1] * .12
                                       for word in regions['unread']):
        return []
    deadline = min(time.monotonic() + 12, deadline) if deadline is not None else time.monotonic() + 12
    try:
        with tempfile.TemporaryDirectory(prefix='dentro-header-') as folder:
            path = Path(folder) / 'comparison.pdf'
            raw, errors = _run([sys.executable, '-m', 'rebuild.native.dossier_header_artifact',
                                str(document.path), str(page), document.document_sha256, str(path)],
                               deadline, 16 * 1024, serial_omp=True)
            report = json.loads(raw)
            if errors or not report:
                return []
            if report['source_sha256'] != document.document_sha256 or report['source_page'] != page:
                return []
            original, _ = render_ocr_region(document, page, None, deadline=deadline)
            comparison, _ = render_ocr_region(replace(document, path=path, page_count=1), 1, None, deadline=deadline)
        return _certify_rasters(original, comparison, report, regions, source_render_sha256)
    except (NativeExtractionError, OSError, ValueError):
        return []


def _certify_rasters(original, comparison, report, regions, source_render_sha256):
    source = _read_raster(original, source_render_sha256)
    comparison_sha256 = digest(comparison)
    background = _read_raster(comparison, comparison_sha256)
    if source.size != background.size:
        return []
    boxes = _isolated_changes(source, background, report['draws'])
    if boxes is None:
        return []
    unread = {word['order'] for word in regions['unread']}
    result = []
    for draw, box in zip(report['draws'], boxes):
        if membership := _artifact_words(source, box, regions, unread):
            targets, members = membership
            result.append({'target_orders': targets, 'evidence': {
                'method': 'publisher-pagination-header', 'literal': None, 'source_words': members,
                'source_page': report['source_page'], 'source_pdf_sha256': report['source_sha256'],
                'source_render_sha256': source_render_sha256, 'comparison_render_sha256': comparison_sha256,
                'source_crop_rgb_sha256': digest(source.crop(box).tobytes()), 'crop_pixels': box,
                'draw': draw, 'all_suppressed_draws': report['draws'], 'pypdf_version': report['pypdf_version'],
                'dpi': DPI}})
    return result
