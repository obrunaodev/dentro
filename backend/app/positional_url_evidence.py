"""Verify narrowly scoped wrapped PDF URLs without relaxing numeric completeness."""
import hashlib
import math
import re
import tempfile
from contextlib import contextmanager
from collections import Counter
from xml.etree import ElementTree

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from .pdf_text import ExtractionError, _bounded_output, native_pdf_page

NUMBER = re.compile(r'\b\d+(?:[.,/]\d+)*\b')
PREFIX = re.compile(r'https?://[A-Za-z0-9._~%/-]+_\Z')
CONTINUATION = re.compile(r'[0-9][A-Za-z0-9._~-]*\.pdf\Z', re.IGNORECASE)
PROOF_VERSION = 1


def _sha(value):
    return hashlib.sha256(value).hexdigest()


def _box(element, width, height):
    bounds = [float(element.attrib[key]) for key in ('xMin', 'yMin', 'xMax', 'yMax')]
    x, y, right, bottom = bounds
    # Poppler can report a glyph extending slightly beyond a clipped page edge.
    if not all(math.isfinite(value) for value in bounds) or not (0 <= x < width and x < right <= width + 2 and 0 <= y < bottom <= height):
        raise ValueError('Invalid word coordinates')
    return [x, y, min(right, width), bottom]


def _candidates(raw):
    if not isinstance(raw, bytes) or len(raw) > 10 * 1024 * 1024:
        raise ValueError('Invalid coordinate output')
    pages = ElementTree.fromstring(raw).findall('.//{*}page')
    if len(pages) != 1:
        raise ValueError('Invalid physical page count')
    page = pages[0]
    width, height = float(page.attrib['width']), float(page.attrib['height'])
    if not all(math.isfinite(v) and 0 < v <= 14400 for v in (width, height)):
        raise ValueError('Invalid page dimensions')
    elements = page.findall('.//{*}word')
    if len(elements) > 20000:
        raise ValueError('Too many PDF words')
    words = {word: _box(word, width, height) for word in elements}
    blocks = page.findall('./{*}flow/{*}block')
    if len(blocks) > 20000 or len(blocks) != len(page.findall('.//{*}block')):
        raise ValueError('Invalid PDF block structure')
    found, examined = [], 0
    for block in blocks:
        lines = block.findall('./{*}line')
        block_words = {word for line in lines for word in line.findall('./{*}word')}
        for first, second in zip(lines, lines[1:]):
            before, after = first.findall('./{*}word'), second.findall('./{*}word')
            if not before or len(after) != 1:
                continue
            prefix, suffix = before[-1], after[0]
            if not PREFIX.fullmatch(prefix.text or '') or not CONTINUATION.fullmatch(suffix.text or ''):
                continue
            examined += 1
            if examined > 8:
                raise ValueError('Too many URL candidates')
            if float(prefix.attrib['xMax']) > width or float(suffix.attrib['xMax']) > width:
                continue
            a, b = words[prefix], words[suffix]
            block_left = min(words[word][0] for word in block_words)
            block_right = max(words[word][2] for word in block_words)
            gap = b[1] - a[3]
            if (abs(b[0] - block_left) > 2 or abs(a[2] - block_right) > 2
                    or b[0] > a[0] or b[2] <= a[0]
                    or not 0 <= gap <= max(a[3] - a[1], b[3] - b[1]) * .5
                    or any(words[word][2] > a[0] or words[word][1] >= a[3]
                           or words[word][3] <= a[1] for word in before[:-1])):
                continue
            # Reject any other block intersecting the wrap corridor, including overlapping columns.
            if any(word not in block_words and box[0] < block_right and box[2] > block_left
                   and box[1] < b[3] and box[3] > a[1] for word, box in words.items()):
                continue
            allowed = set(before) | {suffix}
            if any(word not in allowed and words[word][1] < b[3]
                   and words[word][3] > a[1] for word in block_words):
                continue
            found.append((prefix.text, suffix.text, a, b))
    return found


@contextmanager
def pinned_pdf(path, digest):
    """Read bounded bytes once and pin the verified copy for every PDF parser."""
    if not isinstance(path, str) or not path or not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest):
        raise ValueError('Invalid archived PDF proof input')
    with open(path, 'rb') as source:
        body = source.read(25 * 1024 * 1024 + 1)
    if len(body) > 25 * 1024 * 1024 or _sha(body) != digest:
        raise ValueError('Archived PDF digest or size mismatch')
    with tempfile.TemporaryDirectory(prefix='dentro-url-proof-') as folder:
        target = folder + '/input.pdf'
        with open(target, 'xb') as output:
            output.write(body)
        yield target


def _build_url_proof(path, digest, original, page):
    if (not isinstance(path, str) or not isinstance(digest, str) or len(digest) != 64
            or not isinstance(original, dict) or not isinstance(page, dict)
            or type(page.get('page')) is not int or page['page'] < 1
            or original.get('page') != page['page'] or not isinstance(original.get('text'), str)
            or not isinstance(page.get('text'), str)):
        return None
    try:
        number = page['page']
        if native_pdf_page(path, number)['text'] != original['text']:
            return None
        reader = PdfReader(path)
        if reader.is_encrypted or number > len(reader.pages):
            return None
        secondary = reader.pages[number - 1].extract_text() or ''
        raw = _bounded_output(['pdftotext', '-f', str(number), '-l', str(number),
                               '-bbox-layout', '-enc', 'UTF-8', path, '-'])
        candidates = _candidates(raw)
        missing = Counter(NUMBER.findall(original['text'])) - Counter(NUMBER.findall(page['text']))
        if len(candidates) != 1 or not missing:
            return None
        prefix, suffix, before, after = candidates[0]
        joined = prefix + suffix
        if (original['text'].count(prefix) != 1 or original['text'].count(suffix) != 1
                or page['text'].count(joined) != 1 or page['text'].count(prefix) != 1
                or page['text'].count(suffix) != 1
                or len(re.findall(r'(?<!\S)' + re.escape(joined) + r'(?=\s|$)', page['text'])) != 1
                or secondary.count(prefix) != 1 or secondary.count(suffix) != 1
                or len(re.findall(r'(?<!\S)' + re.escape(prefix) + r'[ \t]*\r?\n[ \t]*' + re.escape(suffix) + r'(?=\s|$)', secondary)) != 1
                or any(NUMBER.findall(original['text']).count(value) != 1
                       or NUMBER.findall(suffix).count(value) != 1 for value in missing)):
            return None
        return {'version': PROOF_VERSION, 'digest': digest, 'page': number,
                'native_sha256': _sha(original['text'].encode()), 'candidate_sha256': _sha(page['text'].encode()),
                'coordinates_sha256': _sha(raw), 'secondary_sha256': _sha(secondary.encode()),
                'prefix_sha256': _sha(prefix.encode()), 'continuation_sha256': _sha(suffix.encode()),
                'prefix_bounds': before, 'continuation_bounds': after, 'missing_numbers': sorted(missing)}
    except (OSError, ValueError, KeyError, IndexError, ElementTree.ParseError, PyPdfError, ExtractionError):
        return None


def quality_with_url_proof(path, digest, page, original, *, revalidate=False):
    """Regenerate the narrow proof; callers must supervise this potentially expensive PDF parsing."""
    if (not isinstance(path, str) or not path or not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest)
            or not isinstance(page, dict) or not isinstance(original, dict) or type(revalidate) is not bool
            or type(page.get('page')) is not int or type(original.get('page')) is not int or original['page'] != page['page']
            or not isinstance(page.get('text'), str) or not isinstance(original.get('text'), str)
            or len(page['text'].encode()) > 512 * 1024 or len(original['text'].encode()) > 10 * 1024 * 1024):
        raise ValueError('Invalid URL proof candidate')
    from .document_quality import page_quality
    check = page_quality(page, 'vision', original)
    if check['reason'] != 'numeric_evidence_missing':
        return page, ({'accepted': False, 'reason': 'positional_proof_not_required', 'stage': 'vision'}
                      if check['accepted'] else check)
    if page.get('uncertain') is not False or not isinstance(page.get('verification'), dict) or page['verification'].get('accepted') is not True:
        return page, {'accepted': False, 'reason': 'vision_not_independently_verified', 'stage': 'vision'}
    try:
        with pinned_pdf(path, digest) as pinned:
            proof = _build_url_proof(pinned, digest, original, page)
    except (OSError, ValueError):
        proof = None
    if proof is None or revalidate and page.get('url_continuation_proof') != proof:
        return page, check
    return {**page, 'url_continuation_proof': proof}, {
        'accepted': True, 'reason': 'url_continuation_verified', 'stage': 'vision'}
