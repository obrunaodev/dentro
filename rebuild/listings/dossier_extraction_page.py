"""Produce bounded, source-bound dossier text for retrieval."""
from dataclasses import dataclass, field
from html.parser import HTMLParser
import io
import re
import shutil
import time

from PIL import Image

from rebuild.extraction.validation import decide
from rebuild.institutions.source import canonical, digest
from rebuild.native.adapter import NativeExtractionError, SECONDS, _run
from rebuild.native.ocr import ocr_document_page, page_dimensions
from rebuild.repair.scan_policy import decide as observe_ocr


@dataclass(frozen=True)
class Evidence:
    """Record a retrieval decision and its exact method, separate from the source body."""

    state: str
    method: str
    version: str
    text: str | None = None
    issue: str | None = None
    decision: dict = field(default_factory=dict)


def _tool(name):
    path = shutil.which(name)
    if path is None:
        raise NativeExtractionError(f'Installed {name} required')
    return path


def image_inventory(document, page=None):
    """Find painted image sizes on all pages without extracting image assets."""
    pages = [] if page is None else ['-f', str(page), '-l', str(page)]
    raw, errors = _run([_tool('pdfimages'), '-list', *pages, str(document.path)],
                       time.monotonic() + SECONDS, 4 * 1024 * 1024)
    if errors:
        raise NativeExtractionError('Image inventory reported source warnings')
    lines = raw.decode('ascii').splitlines()
    if len(lines) < 2 or lines[0].split()[:5] != ['page', 'num', 'type', 'width', 'height']:
        raise NativeExtractionError('Malformed PDF image inventory')
    images = {}
    for line in lines[2:]:
        row = line.split()
        if len(row) != 16 or not row[0].isdigit() or not 1 <= int(row[0]) <= document.page_count:
            raise NativeExtractionError('Malformed PDF image row')
        if row[2] != 'image':
            continue
        if all(re.fullmatch(r'[0-9]+', row[i]) and int(row[i]) for i in (3, 4, 12, 13)):
            size = (72 * int(row[3]) / int(row[12]), 72 * int(row[4]) / int(row[13]))
        else:
            size = None
        images.setdefault(int(row[0]), []).append(size)
    return images


def _mixed(width, height, images):
    # Small logos are common. Large painted images can carry text missing from the native layer.
    return any(size is None or (size[0] >= width * .20 and size[1] >= height * .10
               and size[0] * size[1] >= width * height * .08) for size in images)


def _blank(document, page, deadline):
    raw, errors = _run([_tool('pdftoppm'), '-f', str(page), '-l', str(page),
                        '-scale-to', '1500', '-gray', '-singlefile', str(document.path)],
                       deadline, 3 * 1024 * 1024)
    if errors or not raw.startswith(b'P5\n'):
        raise NativeExtractionError('Blank-page render unavailable')
    with Image.open(io.BytesIO(raw)) as image:
        if image.mode != 'L' or max(image.size) > 1500:
            raise NativeExtractionError('Blank-page raster exceeds its geometry bound')
        return image.getextrema() == (255, 255)


def _context(document):
    return {'content_digest': document.document_sha256, 'page_count': document.page_count,
            'method_name': 'poppler-bbox-layout', 'method_version': document.version}


def _layout(document, page, deadline):
    raw, errors = _run([document.text_tool, '-f', str(page), '-l', str(page), '-layout',
                        '-nopgbrk', '-enc', 'UTF-8', str(document.path), '-'], deadline, 1024 * 1024)
    text = raw.decode().strip('\r\n')
    if (errors or not text.strip() or '\ufffd' in text
            or any(ord(char) < 32 and char not in '\t\r\n' for char in text)):
        raise NativeExtractionError('Layout text unavailable')
    return text


def _overlap(first, second):
    x = min(first[2], second[2]) - max(first[0], second[0])
    y = min(first[3], second[3]) - max(first[1], second[1])
    return x > 0 and y > 0


def _ocr(document, page, native, literal, *, observe, repair):
    candidate = observe(document, page)
    runtime = {key: candidate[key] for key in ('tool_versions', 'configuration')}
    native_dimensions = (native['width'], native['height'])
    qualification = observe_ocr(candidate, _context(document), page, None, runtime, native_dimensions=native_dimensions)
    words = candidate['words']
    version = candidate['method']['version']
    levels = {'literal_verified': False, 'render_sha256': candidate['render_sha256'],
              'ocr_configuration': candidate['configuration'], 'tool_versions': candidate['tool_versions'],
              'poppler_version': document.version, 'native_words': len(native['words']), 'ocr_words': len(words),
              'ocr_candidate_sha256': digest(canonical(candidate)), 'ocr_issues': candidate['issues']}
    if literal and len(words) * len(native['words']) <= 2_000_000:
        words = [word for word in words if not any(_overlap(word['bbox'], item['bbox']) for item in native['words'])]
    elif literal:
        return Evidence('vision_pending', 'tesseract-tsv', version, literal, 'mixed_word_overlap_budget', levels)
    levels['nonoverlapping_ocr_words'] = len(words)
    levels['low_confidence_words'] = sum(word['confidence'] < 50 for word in words)
    levels['minimum_engine_confidence'] = min((word['confidence'] for word in words), default=None)
    clean = [word for word in words if not any(char == '\ufffd' or ord(char) < 32 for char in word['text'])]
    text = ' '.join(word['text'] for word in clean)
    readable = (bool(words) and candidate['state'] == 'ocr_candidate'
                and levels['low_confidence_words'] == 0 and len(clean) == len(words))
    if readable:
        if literal:
            text = literal + '\n\n' + text
        if len(text.encode()) > 1024 * 1024:
            return Evidence('vision_pending', 'tesseract-tsv', version, literal, 'ocr_text_byte_limit', levels)
        return Evidence('indexed', 'layout+tesseract-tsv' if literal else 'tesseract-tsv', version, text,
                        decision=levels)
    if text and len(text.encode()) <= 1024 * 1024:
        levels['unverified_candidate_text'] = text
    if (repair is not None and not qualification['geometry_word_orders']
            and all(issue['code'] == 'ocr_confidence_missing' for issue in candidate['issues'])):
        clean_orders = {word['order'] for word in clean}
        unread = [word for word in words if word['confidence'] < 50 or word['order'] not in clean_orders]
        repair.update(words=words, unread=unread, native=native['words'] if literal else [],
                      dimensions=(candidate['width'], candidate['height']))
    issue = ('ocr_no_nonoverlapping_text' if not words else 'ocr_engine_or_geometry_unresolved'
             if candidate['issues'] else 'ocr_low_confidence_or_encoding')
    return Evidence('vision_pending', 'tesseract-tsv', version, literal, issue, levels)


def extract_pdf_page(document, page, images, *, observe=ocr_document_page, repair=None):
    """Inspect native geometry first, preserve layout, and request OCR only for gaps."""
    deadline = time.monotonic() + SECONDS
    literal, native, failures = None, None, []
    try:
        native = document.extract(page, deadline=deadline)
        validation = decide(native, _context(document), page)
        if validation['state'] == 'native_evidence':
            literal = _layout(document, page, deadline)
            if images is not None and not _mixed(native['width'], native['height'], images):
                return Evidence('indexed', 'poppler-layout', document.version, literal,
                                decision={'native_words': len(native['words']), 'literal_verified': True,
                                          'reading_order': 'poppler-layout'})
    except (NativeExtractionError, UnicodeError, ValueError) as error:
        failures.append(str(error)[:240])
    try:
        if (native is None or not native['words']) and _blank(document, page, time.monotonic() + SECONDS):
            return Evidence('blank', 'poppler-gray-render', document.version,
                            decision={'render_bound_pixels': 1500, 'all_pixels_white': True})
    except (NativeExtractionError, OSError) as error:
        failures.append(str(error)[:240])
    try:
        if native is None:
            width, height = page_dimensions(document, page, deadline=time.monotonic() + SECONDS)
            native = {'width': width, 'height': height, 'words': []}
        result = _ocr(document, page, native, literal, observe=observe, repair=repair)
        if failures:
            result.decision['native_or_blank_issues'] = failures
        return result
    except (NativeExtractionError, UnicodeError, OSError, ValueError) as error:
        return Evidence('cpu_failed', 'cpu-extraction', document.version, literal, str(error)[:240],
                        {'native_or_blank_issues': failures, 'vision_eligible': native is not None})


class _AttachmentHTML(HTMLParser):
    blocks = {'h1', 'h2', 'h3', 'h4', 'p', 'br', 'li', 'div', 'table', 'tr', 'td', 'th', 'body'}
    ignored = {'head', 'script', 'style', 'template', 'noscript', 'iframe'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.parts = []

    def handle_starttag(self, tag, _attrs):
        if tag in self.ignored:
            self.hidden.append(tag)
        self._break(tag)

    def handle_endtag(self, tag):
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()
        self._break(tag)

    def handle_data(self, data):
        if not self.hidden and data.strip():
            self.parts.append(' '.join(data.split()))

    def _break(self, tag):
        if tag in self.blocks and not self.hidden and self.parts and self.parts[-1] != '\n':
            self.parts.append('\n')


def extract_html(raw):
    """Index one inert HTML attachment as a logical unit, without loading subresources."""
    try:
        document = _AttachmentHTML()
        document.feed(raw.decode('utf-8-sig'))
        document.close()
    except (UnicodeError, ValueError) as error:
        return Evidence('unsupported', 'htmlparser', '1', issue=str(error)[:240])
    text = ' '.join(document.parts).strip()
    if not text or len(text.encode()) > 1024 * 1024 or '\0' in text:
        return Evidence('unsupported', 'htmlparser', '1', issue='html_text_empty_or_outside_bounds')
    return Evidence('indexed', 'htmlparser', '1', text,
                    decision={'literal_verified': True, 'scope': 'static_attachment_text'})
