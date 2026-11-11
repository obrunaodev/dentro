"""Read bounded internal PDF links against one pinned immutable document."""
import json
import math
import sys
import time
from xml.etree import ElementTree

from collectors.banks import normalized
from pypdf import PdfReader
from pypdf.generic import ArrayObject, IndirectObject
from .pdf_text import _bounded_output
from .positional_url_evidence import pinned_pdf


def _geometry(page):
    box = [float(value) for value in page.mediabox]
    if page.rotation != 0 or box[:2] != [0, 0] or list(page.cropbox) != list(page.mediabox):
        raise ValueError('Unsupported internal link page geometry')
    if not all(math.isfinite(value) for value in box) or not all(0 < value <= 14400 for value in box[2:]):
        raise ValueError('Invalid internal link page dimensions')
    return box[2:]


def _words(path, number, timeout=5):
    raw = _bounded_output(['pdftotext', '-f', str(number), '-l', str(number), '-bbox-layout', path, '-'], timeout=timeout)
    pages = ElementTree.fromstring(raw).findall('.//{*}page')
    if len(pages) != 1:
        raise ValueError('Internal link requires one physical coordinate page')
    words = pages[0].findall('.//{*}word')
    if len(words) > 20000:
        raise ValueError('Too many internal link words')
    return [(word.text or '', [float(word.attrib[key]) for key in ('xMin', 'yMin', 'xMax', 'yMax')]) for word in words]


def _coordinate_page(cache, path, number, deadline):
    if number not in cache:
        remaining = deadline-time.monotonic()
        if len(cache) >= 16 or remaining <= 0:
            raise ValueError('Internal link coordinate budget exhausted')
        cache[number] = _words(path,number,min(5,remaining))
    return cache[number]


def _literal(words, rect, height):
    left, bottom, right, top = rect
    selected = [text for text, (x, y, r, b) in words
                if left - 1 <= (x+r)/2 <= right + 1 and height-top-1 <= (y+b)/2 <= height-bottom+1]
    return ' '.join(selected)[:1001]


def _annotation(reader, annotation, number, width, height):
    rect = annotation.get('/Rect')
    if not isinstance(rect, ArrayObject) or len(rect) != 4:
        return {'state': 'invalid_rectangle'}
    rect = [float(value) for value in rect]
    if not all(math.isfinite(value) for value in rect) or not (0 <= rect[0] < rect[2] <= width and 0 <= rect[1] < rect[3] <= height):
        return {'state': 'invalid_rectangle'}
    result = {'source_page': number, 'rect': rect}
    if '/A' in annotation:
        action = annotation['/A']
        kind = action.get('/S') if isinstance(action, dict) else None
        return {**result, 'state': 'ambiguous_action' if '/Dest' in annotation else
                'external_action' if kind in ('/URI', '/GoToR', '/Launch') else 'unsupported_action'}
    dest = annotation.get('/Dest')
    if not isinstance(dest, ArrayObject) or len(dest) != 5 or str(dest[1]) != '/XYZ' or not isinstance(dest[0], IndirectObject):
        return {**result, 'state': 'unsupported_destination'}
    target = reader._get_page_number_by_indirect(dest[0])
    if target is None or not 0 <= target < len(reader.pages):
        return {**result, 'state': 'missing_destination_page'}
    tw, th = _geometry(reader.pages[target])
    point = [float(value) for value in dest[2:]]
    if not all(math.isfinite(value) for value in point) or not (0 <= point[0] <= tw and 0 <= point[1] <= th and 0 <= point[2] <= 100):
        return {**result, 'state': 'invalid_destination_coordinates'}
    return {**result, 'state': 'internal', 'target_page': target+1, 'destination': point}


def _source_occurrences(result, number, words):
    groups = {}
    for link in result:
        if link.get('source_page') == number and link['state'] == 'internal':
            groups.setdefault((link['target_page'],tuple(link['destination'])),[]).append(link)
    text = normalized(' '.join(word for word, _ in words)) if words is not None else ''
    for group in groups.values():
        ordered = sorted(group, key=lambda item:(-item['rect'][3], item['rect'][0]))
        literal = normalized(' '.join(item['literal'] for item in ordered))
        count = text.count(literal) if literal and len(ordered) <= 4 else 0
        for item in ordered:
            item['source_occurrences'] = count


def internal_links(path, digest, numbers):
    """Return direct XYZ link receipts; unsupported actions never authorize fetching."""
    if not isinstance(numbers, list) or not 1 <= len(numbers) <= 8 or any(type(n) is not int or not 1 <= n <= 10000 for n in numbers) or len(set(numbers)) != len(numbers):
        raise ValueError('Invalid internal link page batch')
    result, coordinates, deadline = [], {}, time.monotonic()+20
    with pinned_pdf(path, digest) as pinned:
        reader = PdfReader(pinned)
        if reader.is_encrypted or not 1 <= len(reader.pages) <= 10000 or max(numbers) > len(reader.pages):
            raise ValueError('Invalid internal link document bounds')
        for number in numbers:
            page = reader.pages[number-1]
            annotations = page.get('/Annots', [])
            if len(annotations) > 128:
                raise ValueError('Too many internal link annotations')
            try:
                width, height = _geometry(page)
            except ValueError:
                result.append({'source_page':number, 'document_sha256':digest, 'state':'unsupported_geometry'})
                continue
            words = None
            for ordinal, ref in enumerate(annotations):
                annotation = ref.get_object()
                if annotation.get('/Subtype') != '/Link':
                    continue
                try:
                    item = _annotation(reader, annotation, number, width, height)
                except (ValueError, TypeError, KeyError):
                    item = {'source_page': number, 'state': 'invalid_annotation'}
                if item['state'] == 'internal':
                    if words is None:
                        words = _coordinate_page(coordinates,pinned,number,deadline)
                    item['literal'] = _literal(words, item['rect'], height)
                    target = reader.pages[item['target_page']-1]
                    tw, th = _geometry(target)
                    left, top, _ = item['destination']
                    item['target_literal'] = _literal(_coordinate_page(coordinates,pinned,item['target_page'],deadline),
                        [left, max(0, top-16), tw, min(th, top+2)], th)
                if item['state'] == 'internal' and (len(item['literal']) > 1000 or len(item['target_literal']) > 1000):
                    item['state'] = 'oversized_link_label'
                result.append({**item, 'source_page':number, 'annotation': ordinal, 'document_sha256': digest})
            _source_occurrences(result, number, words)
    return result


if __name__ == '__main__':
    print(json.dumps(internal_links(sys.argv[1], sys.argv[2], json.loads(sys.argv[3])), allow_nan=False, ensure_ascii=False))
