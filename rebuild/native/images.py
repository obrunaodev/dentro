"""Locate real embedded images and recover only explicit native-disjoint crop requests."""
import hashlib
import io
import json
import math
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
from xml.etree import ElementTree

from PIL import Image
from rebuild.native.adapter import MAX_PDF_BYTES, MAX_PAGES, NativeExtractionError, _run, _page_count
from rebuild.native.ocr import DPI, SECONDS as OCR_SECONDS, _geometry, _crop, ocr_page

MAX_IMAGES, MAX_BYTES, MAX_XML = 32, 2 * 1024 * 1024, 4 * 1024 * 1024
MAX_TOTAL_BYTES, MAX_PIXELS, MAX_JOBS = 3 * 1024 * 1024, 2000000, 2
CONFIGURATION = {'version': 1, 'zoom': 1, 'origin': 'upper-left', 'image_format': 'extracted-asset', 'dpi': DPI}


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _matrix(old, new):
    a, b, c, d, e, f = old
    g, h, i, j, k, l = new
    return (a*g+c*h, b*g+d*h, a*i+c*j, b*i+d*j, a*k+c*l+e, b*k+d*l+f)


def _guard(path, page):
    from pypdf import PdfReader, __version__
    reader = PdfReader(path, strict=True)
    source = reader.pages[page - 1]
    content = source.get_contents()
    if content is None:
        return {'version': __version__, 'placements': [], 'issues': []}
    if len(content.get_data()) > 8 * 1024 * 1024:
        raise ValueError('Image content-stream bound exceeded')
    operations = content.operations
    if len(operations) > 100000:
        raise ValueError('Image operator bound exceeded')
    matrix, clipped, stack, placements, issues = (1., 0., 0., 1., 0., 0.), False, [], [], []
    resources = source['/Resources'].get('/XObject', {})
    for args, operator in operations:
        if operator == b'q':
            stack.append((matrix, clipped))
        elif operator == b'Q':
            matrix, clipped = stack.pop()
        elif operator == b'cm':
            values = tuple(float(value) for value in args)
            if len(values) != 6 or not all(math.isfinite(value) for value in values):
                raise ValueError('Unsupported image matrix')
            matrix = _matrix(matrix, values)
        elif operator in (b'W', b'W*'):
            clipped = True
        elif operator == b'Do':
            item = resources[args[0]].get_object()
            if item.get('/Subtype') == '/Form':
                issues.append({'code': 'nested_form_unresolved'})
                continue
            if item.get('/Subtype') != '/Image':
                issues.append({'code': 'unsupported_xobject'})
                continue
            a, b, c, d, e, f = matrix
            xs, ys = (e, a+e, c+e, a+c+e), (f, b+f, d+f, b+d+f)
            ref = item.indirect_reference
            flags = ['image_clipping_unresolved'] if clipped else []
            if b != 0 or c != 0 or a <= 0 or d <= 0:
                flags.append('image_transform_unresolved')
            placements.append({'object_ref': [ref.idnum, ref.generation],
                'bbox': [min(xs), float(source.mediabox.height)-max(ys), max(xs), float(source.mediabox.height)-min(ys)],
                'pixel_width': int(item['/Width']), 'pixel_height': int(item['/Height']), 'issues': flags})
        elif operator == b'INLINE IMAGE':
            issues.append({'code': 'inline_image_unresolved'})
        if len(placements) > MAX_IMAGES or len(stack) > 128:
            raise ValueError('Image placement bound exceeded')
    if stack:
        raise ValueError('Unbalanced image graphics state')
    if any(op in (b'f', b'f*') for _, op in operations) and not any(op in (b'Tj', b'TJ') for _, op in operations):
        issues.append({'code': 'vector_content_unclassified'})
    return {'version': __version__, 'placements': placements, 'issues': issues}


def _image(node, ordinal, guard, dimensions, folder):
    try:
        values = [float(node.get(key)) for key in ('left', 'top', 'width', 'height')]
        if not all(math.isfinite(value) for value in values) or min(values[2:]) <= 0:
            raise ValueError('Invalid image geometry')
        left, top, width, height = values
        bbox = [left, top, left + width, top + height]
        asset = Path(node.get('src', ''))
        if (asset.is_symlink() or not asset.resolve().is_relative_to(folder)
                or not asset.is_file() or not 0 < asset.stat().st_size <= MAX_BYTES):
            raise ValueError('Image asset byte bound exceeded')
        raw = asset.read_bytes()
        with Image.open(io.BytesIO(raw)) as image:
            pixels = image.size
            if min(pixels) <= 0 or pixels[0] * pixels[1] > 20000000:
                raise ValueError('Image raster pixel bound exceeded')
    except (ValueError, TypeError, OSError, Image.DecompressionBombError) as error:
        raise NativeExtractionError('Unsupported image placement or asset') from error
    matches = [item for item in guard if (item['pixel_width'], item['pixel_height']) == pixels
               and all(abs(a - b) <= .000002 for a, b in zip(item['bbox'], bbox))]
    issues = list(matches[0]['issues']) if len(matches) == 1 else ['nested_or_unmapped_image']
    if not 0 <= bbox[0] < bbox[2] <= dimensions[0] or not 0 <= bbox[1] < bbox[3] <= dimensions[1]:
        issues.append('image_outside_page')
    return {'ordinal': ordinal, 'object_ref': matches[0]['object_ref'] if len(matches) == 1 else None,
            'bbox': bbox, 'pixel_width': pixels[0], 'pixel_height': pixels[1],
            'image_sha256': _sha(raw), 'byte_count': len(raw), 'issues': issues}


def _placements(raw, guard, dimensions, folder, page):
    if b'<!ENTITY' in raw:
        raise NativeExtractionError('Image XML entities unsupported')
    try:
        nodes = ElementTree.fromstring(raw).findall('page')
        if len(nodes) != 1 or nodes[0].get('number') != str(page):
            raise ValueError('Exact image page required')
        images = nodes[0].findall('image')
        if len(images) > MAX_IMAGES:
            raise ValueError('Image placement count exceeded')
        placements = [_image(node, index, guard['placements'], dimensions, folder) for index, node in enumerate(images)]
        keys = [(item['object_ref'], item['bbox'], item['pixel_width'], item['pixel_height']) for item in placements]
        for item, key in zip(placements, keys):
            if item['object_ref'] is not None and keys.count(key) != 1:
                item['object_ref'] = None
                item['issues'].append('image_object_mapping_ambiguous')
        if sum(item['byte_count'] for item in placements) > MAX_TOTAL_BYTES:
            raise ValueError('Total image asset bytes exceeded')
        return placements
    except (ValueError, ElementTree.ParseError, KeyError) as error:
        raise NativeExtractionError('Bounded image placement metadata required') from error


def inspect_images(raw_pdf, page):
    """Inspect bounded real image placements; empty native text never creates an image."""
    if (not isinstance(raw_pdf, bytes) or not 0 < len(raw_pdf) <= MAX_PDF_BYTES
            or not raw_pdf.startswith(b'%PDF-') or b'%%EOF' not in raw_pdf[-1024:]
            or type(page) is not int or not 1 <= page <= MAX_PAGES):
        raise NativeExtractionError('Bounded complete PDF and one-based page required')
    deadline = time.monotonic() + 30
    tools = {name: shutil.which(name) for name in ('pdfinfo', 'pdftohtml')}
    if any(value is None for value in tools.values()):
        raise NativeExtractionError('Installed Poppler image tools required')
    output, errors = _run([tools['pdftohtml'], '-v'], deadline, 65536)
    version = re.search(rb'pdftohtml version ([0-9]+\.[0-9]+\.[0-9]+)', output + errors)
    if version is None:
        raise NativeExtractionError('Unknown Poppler image-tool version')
    with tempfile.TemporaryDirectory(prefix='dentro-images-') as folder:
        path = Path(folder) / 'source.pdf'
        path.write_bytes(raw_pdf)
        if page > _page_count(path, tools['pdfinfo'], deadline):
            raise NativeExtractionError('Image page exceeds document count')
        width, height = _geometry(path, page, tools['pdfinfo'], deadline)
        command = [tools['pdftohtml'], '-xml', '-noroundcoord', '-zoom', '1', '-f', str(page), '-l', str(page),
                   '-stdout', '-enc', 'UTF-8', str(path), str(Path(folder) / 'images')]
        # XML dataurls are empty in the pinned Poppler build. Real extracted
        # files stay private and get a kernel per-file cap before Poppler runs.
        launcher = 'import os,resource,sys;resource.setrlimit(resource.RLIMIT_FSIZE,(' + str(MAX_BYTES) + ',' + str(MAX_BYTES) + '));os.execv(sys.argv[1],sys.argv[1:])'
        raw, errors = _run([sys.executable, '-B', '-c', launcher, *command], deadline, MAX_XML)
        helper = 'import sys;sys.path.insert(0,' + repr(str(Path(__file__).resolve().parents[2])) + ');from rebuild.native.images import _guard;import json;print(json.dumps(_guard(sys.argv[1],int(sys.argv[2]))))'
        metadata, _ = _run([sys.executable, '-B', '-c', helper, str(path), str(page)], deadline, 65536)
        if errors:
            raise NativeExtractionError('Image XML tool warnings unsupported')
        try:
            guard = json.loads(metadata)
        except (ValueError, UnicodeError) as error:
            raise NativeExtractionError('Image object guard metadata unsupported') from error
        placements = _placements(raw, guard, (width, height), Path(folder), page)
    return {'document_sha256': _sha(raw_pdf), 'page': page, 'width': width, 'height': height, 'units': 'pt',
            'method': {'name': 'poppler-image-placement', 'version': version[1].decode(), 'pypdf': guard['version']},
            'configuration': dict(CONFIGURATION), 'placements': placements, 'issues': guard['issues']}


def _overlap(a, b):
    return max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])


def _box(value):
    return (type(value) is list and len(value) == 4 and all(type(n) in (int, float) and math.isfinite(n) for n in value)
            and value[0] < value[2] and value[1] < value[3])


def _context(native, images, requests):
    if (type(native) is not dict or type(images) is not dict or type(requests) is not list or len(requests) > MAX_IMAGES
            or not isinstance(native.get('document_sha256'), str) or not re.fullmatch('[a-f0-9]{64}', native['document_sha256'])
            or native.get('document_sha256') != images.get('document_sha256') or native.get('page') != images.get('page')
            or type(native.get('page')) is not int or not 1 <= native['page'] <= MAX_PAGES
            or native.get('units') != 'pt' or images.get('units') != 'pt' or images.get('configuration') != CONFIGURATION
            or type(native.get('words')) is not list or len(native['words']) > 100000
            or type(images.get('placements')) is not list or len(images['placements']) > MAX_IMAGES):
        raise NativeExtractionError('Exact native/image page context and bounded requests required')
    for key in ('width', 'height'):
        if (any(type(item.get(key)) not in (int, float) or not math.isfinite(item[key]) or item[key] <= 0 for item in (native, images))
                # pdfinfo prints point dimensions to three decimal places; no
                # coordinate is rescaled to compensate for that rounding.
                or abs(native[key] - images[key]) > .001):
            raise NativeExtractionError('Native and image geometry differ')
    for index, word in enumerate(native['words']):
        if (type(word) is not dict or type(word.get('order')) is not int or word['order'] != index
                or not isinstance(word.get('text'), str) or not 0 < len(word['text']) <= 10000 or not _box(word.get('bbox'))):
            raise NativeExtractionError('Bounded native word references and geometry required')
    for index, item in enumerate(images['placements']):
        if (type(item) is not dict or item.get('ordinal') != index or not _box(item.get('bbox'))
                or type(item.get('issues')) is not list or len(item['issues']) > 32
                or any(not isinstance(reason, str) or not 1 <= len(reason) <= 120 for reason in item['issues'])
                or not isinstance(item.get('image_sha256'), str) or not re.fullmatch('[a-f0-9]{64}', item['image_sha256'])
                or type(item.get('byte_count')) is not int or not 0 < item['byte_count'] <= MAX_BYTES
                or item.get('object_ref') is None and not item['issues']
                or item.get('object_ref') is not None and (type(item['object_ref']) is not list or len(item['object_ref']) != 2
                    or any(type(n) is not int or n < 0 for n in item['object_ref']))):
            raise NativeExtractionError('Actual bounded image placement references required')
    if (type(images.get('issues')) is not list or len(_canonical(native)) > 8 * 1024 * 1024
            or len(_canonical(images)) > MAX_XML or sum(item['byte_count'] for item in images['placements']) > MAX_TOTAL_BYTES):
        raise NativeExtractionError('Image/native evidence metadata bound exceeded')


def plan_image_regions(native, images, requests):
    """Plan only explicit unresolved image requests while preserving exact native evidence."""
    _context(native, images, requests)
    results, seen, physical, jobs, pixels = [], set(), {}, 0, 0
    for request in requests:
        if (type(request) is not dict or set(request) != {'request_id', 'placement', 'crop'}
                or not isinstance(request['request_id'], str) or not 1 <= len(request['request_id']) <= 120
                or request['request_id'] in seen or type(request['placement']) is not int
                or not 0 <= request['placement'] < len(images['placements'])):
            raise NativeExtractionError('Exact unique unresolved image request required')
        seen.add(request['request_id'])
        crop = _crop(request['crop'], native['width'], native['height'])
        place = images['placements'][request['placement']]
        key = _canonical([request['placement'], crop])
        if key in physical:
            results.append({**physical[key], 'request_id': request['request_id'], 'alias_of': physical[key]['request_id']})
            continue
        scale = 72 / DPI
        rounded = [math.floor(n / scale) * scale if index < 2 else math.ceil(n / scale) * scale for index, n in enumerate(crop)]
        overlaps = [word['order'] for word in native['words'] if _overlap(rounded, word['bbox'])]
        reasons = list(place['issues'])
        if not all(place['bbox'][index] <= crop[index] for index in (0, 1)) or not all(crop[index] <= place['bbox'][index] for index in (2, 3)):
            reasons.append('crop_not_contained_in_image')
        if overlaps:reasons.append('successful_native_overlap')
        if any(other['ordinal'] != place['ordinal'] and _overlap(rounded, other['bbox']) for other in images['placements']):
            reasons.append('other_image_overlap')
        size = round((rounded[2] - rounded[0]) / scale) * round((rounded[3] - rounded[1]) / scale)
        if size > MAX_PIXELS or pixels + size > 2 * MAX_PIXELS:reasons.append('crop_pixel_budget')
        if jobs >= MAX_JOBS:reasons.append('ocr_job_budget')
        if not reasons:jobs, pixels = jobs + 1, pixels + size
        region = {'request_id': request['request_id'], 'placement': place['ordinal'], 'crop': crop,
                        'image_sha256': place['image_sha256'], 'state': 'pending' if reasons else 'eligible',
                        'reasons': reasons, 'native_overlap_count': len(overlaps), 'native_overlap_refs': overlaps[:32]}
        results.append(region)
        physical[key] = region
    return {'document_sha256': native['document_sha256'], 'page': native['page'],
            'native_candidate_sha256': _sha(_canonical(native)), 'image_candidate_sha256': _sha(_canonical(images)),
            'regions': results, 'unrequested_placements': [item['ordinal'] for item in images['placements'] if item['ordinal'] not in {r['placement'] for r in results}],
            'issues': [*images['issues'], {'code': 'non_native_vector_or_other_content_not_classified'}]}


def recover_image_regions(raw_pdf, native, images, requests):
    """OCR only proven disjoint requested crops; return candidates and unresolved gaps."""
    plan = plan_image_regions(native, images, requests)
    if not isinstance(raw_pdf, bytes) or not 0 < len(raw_pdf) <= MAX_PDF_BYTES or _sha(raw_pdf) != plan['document_sha256']:
        raise NativeExtractionError('Exact original PDF bytes required for image recovery')
    deadline, observations = time.monotonic() + 90, []
    for region in plan['regions']:
        if region['state'] != 'eligible' or 'alias_of' in region:continue
        if time.monotonic() + OCR_SECONDS > deadline:
            region.update(state='pending', reasons=['recovery_time_budget'])
            continue
        try:
            candidate = ocr_page(raw_pdf, native['page'], tuple(region['crop']))
            aliases = [item['request_id'] for item in plan['regions'] if item.get('alias_of') == region['request_id']]
            observations.append({'request_id': region['request_id'], 'aliases': aliases, 'placement': region['placement'], 'candidate': candidate})
        except NativeExtractionError as error:
            region.update(state='pending', reasons=['ocr_boundary_unresolved'], detail=str(error)[:200])
    current = {region['request_id']: region for region in plan['regions']}
    for region in plan['regions']:
        if 'alias_of' in region:
            original = current[region['alias_of']]
            region.update({key: value for key, value in original.items() if key not in ('request_id', 'alias_of')})
    return {'plan': plan, 'observations': observations}
