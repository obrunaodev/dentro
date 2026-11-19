"""Produce bounded Portuguese/English OCR candidates without accepting facts."""
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
import shutil
import stat
import tempfile
import time

from PIL import Image, __version__ as PILLOW_VERSION
from rebuild.native.adapter import MAX_PDF_BYTES, MAX_PAGES, NativeExtractionError, _run, _page_count, _number

DPI, SECONDS = 200, 45
MAX_PIXELS, MAX_PNG_BYTES, MAX_TSV_BYTES = 20000000, 16 * 1024 * 1024, 8 * 1024 * 1024
MAX_JSON_BYTES = 16 * 1024 * 1024
MAX_WORDS = 100000
FIELDS = ['level', 'page_num', 'block_num', 'par_num', 'line_num', 'word_num',
          'left', 'top', 'width', 'height', 'conf', 'text']
CONFIGURATION = {'policy_version': 1, 'dpi': DPI, 'languages': 'por+eng', 'psm': 3,
                 'crop_rounding': 'floor-ceil', 'coordinate_decimal_places': 6}


def _tools(deadline):
    paths = {name: shutil.which(name) for name in ('pdfinfo', 'pdftoppm', 'tesseract')}
    if any(path is None for path in paths.values()):
        raise NativeExtractionError('Installed Poppler and Tesseract tools required')
    versions = {}
    for name, path in paths.items():
        output, errors = _run([path, '--version' if name == 'tesseract' else '-v'], deadline, 65536)
        pattern = (name + (' ' if name == 'tesseract' else ' version ') + r'([0-9]+\.[0-9]+\.[0-9]+)').encode()
        version = re.search(pattern, output + errors)
        if version is None:
            raise NativeExtractionError('Unrecognized OCR tool version output')
        versions[name] = version[1].decode('ascii')
    versions['pillow'] = PILLOW_VERSION
    return paths, versions


def _languages(raw):
    try:
        lines = raw.decode('utf-8').splitlines()
    except UnicodeError as error:
        raise NativeExtractionError('Invalid Tesseract language metadata') from error
    header = re.fullmatch(r'List of available languages in "([^"\r\n]+)" \(([0-9]+)\):', lines[0]) if lines else None
    available = lines[1:]
    selected = CONFIGURATION['languages'].split('+')
    if (header is None or not 1 <= len(available) <= 256 or len(available) != int(header[2])
            or len(set(available)) != len(available)
            or any(not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,31}', language) for language in available)
            or any(language not in available for language in selected)):
        raise NativeExtractionError('Selected OCR languages are missing or language metadata is ambiguous')
    root = Path(header[1])
    if not root.is_absolute() or not root.is_dir():
        raise NativeExtractionError('Tesseract default traineddata directory is unavailable')
    return root.resolve(), selected, sorted(available)


def _traineddata(root, language, deadline):
    path = root / (language + '.traineddata')
    try:
        info = path.stat()
        if (path.is_symlink() or not path.resolve().is_relative_to(root) or not stat.S_ISREG(info.st_mode)
                or not 0 < info.st_size <= 64 * 1024 * 1024):
            raise NativeExtractionError('Selected traineddata must be a bounded regular local file')
        checksum, size = hashlib.sha256(), 0
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                size += len(chunk)
                if size > info.st_size or time.monotonic() >= deadline:
                    raise NativeExtractionError('OCR traineddata read bounds exceeded')
                checksum.update(chunk)
        if size != info.st_size:
            raise NativeExtractionError('OCR traineddata changed during inspection')
    except OSError as error:
        raise NativeExtractionError('Selected OCR traineddata is unavailable') from error
    return {'language': language, 'bytes': size, 'sha256': checksum.hexdigest()}


def inspect_ocr():
    """Inspect actual OCR tools, selected languages and traineddata without reading a PDF."""
    deadline = time.monotonic() + 15
    tools, versions = _tools(deadline)
    output, errors = _run([tools['tesseract'], '--list-langs'], deadline, 65536)
    if errors:
        raise NativeExtractionError('Tesseract reported unresolved language metadata')
    root, selected, available = _languages(output)
    traineddata = [_traineddata(root, language, deadline) for language in selected]
    encoded = json.dumps(traineddata, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()
    return {'tool_versions': versions, 'configuration': dict(CONFIGURATION),
            'selected_languages': selected, 'available_languages': available, 'traineddata': traineddata,
            'traineddata_manifest_sha256': hashlib.sha256(encoded).hexdigest()}


def _geometry(path, page, tool, deadline):
    output, errors = _run([tool, '-f', str(page), '-l', str(page), '-box', str(path)], deadline, 65536)
    dimensions = re.findall(rb'Page\s+' + str(page).encode() + rb' size:\s+([0-9.]+) x ([0-9.]+) pts', output)
    rotation = re.findall(rb'Page\s+' + str(page).encode() + rb' rot:\s+(-?[0-9]+)', output)
    boxes = {}
    for name in ('MediaBox', 'CropBox'):
        values = re.findall(rb'Page\s+' + str(page).encode() + b' ' + name.encode() + rb':\s+([-0-9.]+)\s+([-0-9.]+)\s+([-0-9.]+)\s+([-0-9.]+)', output)
        if len(values) != 1:
            raise NativeExtractionError('PDF page box unresolved')
        boxes[name] = tuple(_number(value.decode('ascii')) for value in values[0])
    if errors or len(dimensions) != 1 or rotation != [b'0']:
        raise NativeExtractionError('OCR page geometry or rotation unsupported')
    width, height = [_number(value.decode('ascii')) for value in dimensions[0]]
    if (not all(math.isfinite(value) for value in (width, height, *boxes['MediaBox'], *boxes['CropBox']))
            or width <= 0 or height <= 0 or boxes['MediaBox'] != boxes['CropBox'] or boxes['MediaBox'][:2] != (0, 0)):
        raise NativeExtractionError('Nonstandard OCR page boxes unsupported')
    if math.ceil(width * DPI / 72) * math.ceil(height * DPI / 72) > MAX_PIXELS:
        raise NativeExtractionError('OCR render pixel budget exceeded')
    return width, height


def _crop(crop, width, height):
    if crop is None:
        return [0.0, 0.0, width, height]
    if not isinstance(crop, tuple) or len(crop) != 4 or any(type(value) not in (int, float) for value in crop):
        raise NativeExtractionError('Four PDF-point crop coordinates required')
    x0, y0, x1, y1 = crop
    if not all(math.isfinite(value) for value in crop) or not 0 <= x0 < x1 <= width or not 0 <= y0 < y1 <= height:
        raise NativeExtractionError('Crop must lie inside the requested page')
    return [float(value) for value in crop]


def _render(path, page, dimensions, crop, tools, deadline):
    raw, errors = _run([tools['pdftoppm'], '-f', str(page), '-l', str(page), '-r', str(DPI),
                        '-png', '-singlefile', str(path)], deadline, MAX_PNG_BYTES)
    if errors or not raw.startswith(b'\x89PNG\r\n\x1a\n'):
        raise NativeExtractionError('Poppler did not produce a clean PNG render')
    try:
        with Image.open(io.BytesIO(raw)) as source:
            pixel_width, pixel_height = source.size
            if source.format != 'PNG' or pixel_width * pixel_height > MAX_PIXELS:
                raise NativeExtractionError('OCR raster pixel budget exceeded')
            expected = [math.ceil(value * DPI / 72) for value in dimensions]
            # pdfinfo rounds point dimensions before printing them; crossing an
            # integer raster boundary can change ceil by at most one pixel.
            if any(abs(actual - target) > 1 for actual, target in zip(source.size, expected)):
                raise NativeExtractionError('OCR raster dimensions disagree with PDF geometry')
            # Poppler rounds the raster extent up to whole pixels; those padded
            # edge pixels must not stretch every word's PDF-point coordinates.
            sx = sy = 72 / DPI
            box = [math.floor(crop[0] / sx), math.floor(crop[1] / sy),
                   min(pixel_width, math.ceil(crop[2] / sx)), min(pixel_height, math.ceil(crop[3] / sy))]
            image = source.convert('RGB').crop(box)
            output = io.BytesIO()
            image.save(output, format='PNG')
            png = output.getvalue()
    except (OSError, Image.DecompressionBombError) as error:
        raise NativeExtractionError('OCR render could not be decoded') from error
    if not 0 < len(png) <= MAX_PNG_BYTES:
        raise NativeExtractionError('OCR PNG byte budget exceeded')
    rendering = {'pixel_width': pixel_width, 'pixel_height': pixel_height,
                 'crop_pixels': box, 'crop_pdf_points': [round(box[0] * sx, 6), round(box[1] * sy, 6),
                                                       round(box[2] * sx, 6), round(box[3] * sy, 6)],
                 'cropped_pixel_width': box[2] - box[0], 'cropped_pixel_height': box[3] - box[1]}
    return png, rendering, sx, sy


def _word(row, order, rendering, sx, sy):
    coordinates = [row[key] for key in ('left', 'top', 'width', 'height')]
    if any(value is None or not re.fullmatch(r'[0-9]+', value) for value in coordinates):
        raise NativeExtractionError('Invalid OCR pixel coordinates')
    left, top, width, height = [int(value) for value in coordinates]
    if width <= 0 or height <= 0 or left + width > rendering['cropped_pixel_width'] or top + height > rendering['cropped_pixel_height']:
        raise NativeExtractionError('OCR word lies outside the rendered crop')
    confidence = row['conf']
    if confidence is None or not re.fullmatch(r'-?[0-9]+(?:\.[0-9]+)?', confidence):
        raise NativeExtractionError('Invalid OCR confidence')
    confidence = float(confidence)
    if not math.isfinite(confidence) or not (0 <= confidence <= 100 or confidence == -1):
        raise NativeExtractionError('OCR confidence outside engine bounds')
    x, y = rendering['crop_pixels'][:2]
    return {'order': order, 'text': row['text'], 'confidence': confidence,
            'bbox': [round((x + left) * sx, 6), round((y + top) * sy, 6),
                     round((x + left + width) * sx, 6), round((y + top + height) * sy, 6)]}


def _words(raw, rendering, sx, sy):
    words = []
    try:
        reader = csv.DictReader(io.StringIO(raw.decode('utf-8')), delimiter='\t', quoting=csv.QUOTE_NONE)
        if reader.fieldnames != FIELDS:
            raise NativeExtractionError('Unexpected OCR TSV fields')
        for row in reader:
            if None in row or any(value is None for value in row.values()) or row['level'] not in ('1', '2', '3', '4', '5'):
                raise NativeExtractionError('Malformed OCR TSV row')
            if row['level'] != '5' or not row['text'].strip():
                continue
            if row['page_num'] != '1':
                raise NativeExtractionError('OCR word belongs to another raster page')
            if len(words) >= MAX_WORDS:
                raise NativeExtractionError('OCR word budget exceeded')
            words.append(_word(row, len(words), rendering, sx, sy))
    except (UnicodeError, csv.Error) as error:
        raise NativeExtractionError('Malformed OCR TSV output') from error
    issues = [] if words else [{'code': 'ocr_text_empty'}]
    if any(word['confidence'] == -1 for word in words):
        issues.append({'code': 'ocr_confidence_missing'})
    return words, issues


def _recognize(tool, raster, deadline, output_limit):
    # Page workers supply concurrency. A multithreaded Tesseract process oversubscribes a one-core worker.
    output, _ = _run([tool, str(raster), 'stdout', '-l', 'por+eng', '--psm', '3', 'tsv'],
                     deadline, output_limit, serial_omp=True)
    return output


def ocr_page(raw_pdf, one_based_page, crop=None):
    """Render and OCR one bounded page/crop as unaccepted word/box candidates."""
    if not isinstance(raw_pdf, bytes) or not 0 < len(raw_pdf) <= MAX_PDF_BYTES:
        raise NativeExtractionError('Bounded PDF bytes required')
    if not raw_pdf.startswith(b'%PDF-') or b'%%EOF' not in raw_pdf[-1024:]:
        raise NativeExtractionError('Complete PDF envelope required')
    if type(one_based_page) is not int or not 1 <= one_based_page <= MAX_PAGES:
        raise NativeExtractionError('Bounded one-based page required')
    deadline = time.monotonic() + SECONDS
    tools, versions = _tools(deadline)
    with tempfile.TemporaryDirectory(prefix='dentro-ocr-') as folder:
        path = Path(folder) / 'source.pdf'
        path.write_bytes(raw_pdf)
        count = _page_count(path, tools['pdfinfo'], deadline)
        if one_based_page > count:
            raise NativeExtractionError('Requested page exceeds document page count')
        return _observe(path, hashlib.sha256(raw_pdf).hexdigest(), count, one_based_page,
                        crop, tools, versions, deadline)


def ocr_document_page(document, page, crop=None, *, focused=False, raw_line=False):
    """OCR a page of an already staged and verified NativeDocument."""
    if type(page) is not int or not 1 <= page <= document.page_count:
        raise NativeExtractionError('Requested page exceeds document page count')
    if raw_line and (not focused or crop is None):
        raise NativeExtractionError('Raw line OCR requires a focused crop')
    deadline = time.monotonic() + SECONDS
    tools, versions = _tools(deadline)
    return _observe(document.path, document.document_sha256, document.page_count, page,
                    crop, tools, versions, deadline, focused=focused, raw_line=raw_line)


def render_ocr_region(document, page, crop, *, deadline=None):
    """Render a bounded region with the same grid as the page OCR checkpoint."""
    tool_deadline = time.monotonic() + SECONDS
    deadline = tool_deadline if deadline is None else min(deadline, tool_deadline)
    dimensions = page_dimensions(document, page, deadline=deadline)
    requested = _crop(crop, *dimensions)
    tool = shutil.which('pdftoppm')
    if tool is None:
        raise NativeExtractionError('Installed pdftoppm required')
    return _render(document.path, page, dimensions, requested, {'pdftoppm': tool}, deadline)[:2]


def page_dimensions(document, page, *, deadline):
    """Read independent PDF page geometry for render-based recovery."""
    if type(page) is not int or not 1 <= page <= document.page_count:
        raise NativeExtractionError('Requested page exceeds document page count')
    tool = shutil.which('pdfinfo')
    if tool is None:
        raise NativeExtractionError('Installed pdfinfo required')
    return _geometry(document.path, page, tool, deadline)


def _observe(path, checksum, count, one_based_page, crop, tools, versions, deadline, *, focused=False, raw_line=False):
    width, height = _geometry(path, one_based_page, tools['pdfinfo'], deadline)
    requested = _crop(crop, width, height)
    png, rendering, sx, sy = _render(path, one_based_page, (width, height), requested, tools, deadline)
    psm = 13 if raw_line else 7 if focused else CONFIGURATION['psm']
    with tempfile.TemporaryDirectory(prefix='dentro-ocr-raster-') as folder:
        raster = Path(folder) / 'render.png'
        raster.write_bytes(png)
        if focused:
            raw, _ = _run([tools['tesseract'], str(raster), 'stdout', '-l', CONFIGURATION['languages'],
                           '--psm', str(psm), 'tsv'], deadline, MAX_TSV_BYTES, serial_omp=True)
        else:
            raw = _recognize(tools['tesseract'], raster, deadline, MAX_TSV_BYTES)
        words, issues = _words(raw, rendering, sx, sy)
    if any(word['bbox'][0] < 0 or word['bbox'][1] < 0 or word['bbox'][2] > width or word['bbox'][3] > height for word in words):
        issues.append({'code': 'ocr_word_bbox_outside_page'})
    candidate = {'format_version': 1, 'document_sha256': checksum,
            'page': one_based_page, 'page_count': count, 'width': width, 'height': height, 'units': 'pt',
            'render_sha256': hashlib.sha256(png).hexdigest(), 'rendering': rendering, 'requested_crop': requested,
            'configuration': dict(CONFIGURATION, psm=psm), 'tool_versions': versions,
            'method': {'name': 'tesseract-tsv', 'version': versions['tesseract']},
            'words': words, 'issues': issues, 'state': 'unresolved' if issues else 'ocr_candidate'}
    if len(json.dumps(candidate, ensure_ascii=False, allow_nan=False).encode()) > MAX_JSON_BYTES:
        raise NativeExtractionError('OCR candidate JSON budget exceeded')
    return candidate
