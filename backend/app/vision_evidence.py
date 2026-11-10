"""Independently verify OCR omissions at bounded native PDF coordinates."""
import hashlib
import math
import re
from xml.etree import ElementTree

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from .pdf_ocr import recognize_region
from .pdf_text import ExtractionError

VERIFICATION_VERSION = 3


def confirm_numeric_regions(path, number, missing, run):
    """Require two native parsers and rendered-region OCR to confirm missing digit groups."""
    if (not isinstance(path, str) or type(number) is not int or number < 1 or not callable(run)
            or not isinstance(missing, list) or any(not isinstance(value, str) or not value.isdecimal() for value in missing)):
        raise ValueError('Invalid numeric evidence request')
    proof = {'confirmed': [], 'regions': []}
    if not missing or len(missing) > 4:
        return proof
    try:
        pages = PdfReader(path).pages
        if number > len(pages):
            raise ValueError('Numeric evidence page is outside the PDF')
        secondary = pages[number - 1].extract_text() or ''
        raw = run(['pdftotext', '-f', str(number), '-l', str(number), '-bbox-layout', '-enc', 'UTF-8', path, '-'])
        regions = numeric_regions(raw, missing)
        proof['secondary_sha256'] = hashlib.sha256(secondary.encode()).hexdigest()
        proof['coordinates_sha256'] = hashlib.sha256(raw).hexdigest()
        observed = set(re.findall(r'\d+', secondary))
        for digit, bounds in regions:
            if digit not in observed or digit in proof['confirmed'] or len(proof['regions']) >= 4:
                continue
            ocr = recognize_region(path, number, bounds, run)
            if ocr is None:
                break
            matches = [candidate for candidate in ocr['candidates']
                       if candidate['confidence'] >= 75 and digit in set(re.findall(r'\d+', candidate['text']))]
            method = 'isolated'
            if not matches:
                # Superscripts and punctuation can be clipped by a tight crop.
                # Add only two points of context and accept a single focused OCR word.
                contextual = recognize_region(path, number, bounds, run, contextual=True)
                if contextual is not None:
                    matches = [candidate for candidate in contextual['candidates']
                               if candidate['confidence'] >= 75 and re.findall(r'\d+', candidate['text']) == [digit]]
                    if matches:
                        method = 'contextual'
            ocr = max(matches, key=lambda item: item['confidence']) if matches else ocr
            confirmed = bool(matches)
            proof['regions'].append({'number': digit, 'bounds': bounds, 'confidence': ocr['confidence'],
                                     'text_sha256': hashlib.sha256(ocr['text'].encode()).hexdigest(), 'confirmed': confirmed,
                                     'method': method})
            if confirmed:
                proof['confirmed'].append(digit)
    except (PyPdfError, ExtractionError, ValueError, ElementTree.ParseError, OSError) as error:
        proof['error'] = type(error).__name__
    return proof


def numeric_regions(raw, missing):
    """Find small word crops from Poppler coordinates, rejecting invalid page geometry."""
    if (not isinstance(raw, bytes) or not isinstance(missing, list) or len(raw) > 10 * 1024 * 1024
            or any(not isinstance(value, str) or not value.isdecimal() for value in missing)):
        raise ValueError('Invalid PDF coordinate response')
    root = ElementTree.fromstring(raw)
    pages = root.findall('.//{*}page')
    if len(pages) != 1:
        raise ValueError('Expected one physical page of coordinates')
    page = pages[0]
    if not {'width', 'height'} <= page.attrib.keys():
        raise ValueError('Missing PDF page dimensions')
    width, height = float(page.attrib['width']), float(page.attrib['height'])
    if not all(math.isfinite(v) and 0 < v <= 14400 for v in (width, height)):
        raise ValueError('Invalid PDF page dimensions')
    result = []
    for word in page.findall('.//{*}word'):
        hits = set(re.findall(r'\d+', word.text or '')) & set(missing)
        if not hits:
            continue
        keys = ('xMin', 'yMin', 'xMax', 'yMax')
        if not set(keys) <= word.attrib.keys():
            raise ValueError('Missing native word coordinates')
        x, y, right, bottom = [float(word.attrib[k]) for k in keys]
        if not all(math.isfinite(v) for v in (x, y, right, bottom)) or not 0 <= x < right <= width or not 0 <= y < bottom <= height:
            raise ValueError('Invalid native word coordinates')
        # Nearby numeric fields can merge during OCR; isolate the actual word.
        left, top = max(0, x - 1), max(0, y - 3)
        right, bottom = min(width, right + 1), min(height, bottom + 3)
        if right - left <= 216 and bottom - top <= 216:
            result.extend((hit, [left, top, right - left, bottom - top]) for hit in sorted(hits))
        if len(result) >= 8:
            break
    return result
