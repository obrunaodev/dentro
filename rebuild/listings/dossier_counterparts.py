"""Audit supplemental native-PDF spans against exact unresolved dossier evidence."""
from dataclasses import dataclass
from math import isfinite
import re
import time
from urllib.parse import urlsplit

from rebuild.evidence.spool import MAX_REVIEWED_PDF_BYTES
from rebuild.institutions.source import canonical, digest
from rebuild.listings.dossier_extraction_page import _overlap
from rebuild.listings.dossier_extraction_regions import _literal, page_regions
from rebuild.listings.dossier_table_cells import _contains, _numeric_tokens
from rebuild.native.adapter import MAX_PAGES, NativeExtractionError, open_document
from rebuild.native.ocr import render_ocr_region

_MAX_WORDS = 128
_SHA256 = re.compile('[0-9a-f]{64}')


@dataclass(frozen=True)
class PageSpan:
    """Identify an exact PDF version, physical page and PDF-point rectangle."""

    sha256: str
    page: int
    bbox: tuple[float, float, float, float]

    def __post_init__(self):
        if (not isinstance(self.sha256, str) or not _SHA256.fullmatch(self.sha256)
                or type(self.page) is not int or not 1 <= self.page <= MAX_PAGES
                or not isinstance(self.bbox, tuple) or len(self.bbox) != 4
                or any(type(edge) not in (float, int) or not 0 <= edge <= 1000000 for edge in self.bbox)
                or not (self.bbox[0] < self.bbox[2] and self.bbox[1] < self.bbox[3])):
            raise ValueError('Exact PDF digest, physical page and positive rectangle required')

    def receipt(self):
        """Return the bound physical span in the evidence format."""
        return {'sha256': self.sha256, 'page': self.page, 'bbox_pdf_points': self.bbox}


def _span_words(candidate, span, label):
    if not _contains((0, 0, candidate['width'], candidate['height']), span.bbox):
        raise NativeExtractionError(f'{label} lies outside the exact PDF page')
    words = [word for word in candidate['words'] if _overlap(word['bbox'], span.bbox)]
    if (not 0 < len(words) <= _MAX_WORDS
            or any(not _contains(span.bbox, word['bbox']) for word in words)):
        raise NativeExtractionError(f'{label} has partial, missing or excessive words')
    literal = ' '.join(_literal(word['text']) for word in words)
    if not literal or len(literal.encode()) > 8192 or any(not char.isprintable() for char in literal):
        raise NativeExtractionError(f'{label} literal exceeds the evidence format')
    return words, literal


def _native_span(raw_pdf, span, deadline):
    if (not isinstance(raw_pdf, bytes) or not 0 < len(raw_pdf) <= MAX_REVIEWED_PDF_BYTES
            or digest(raw_pdf) != span.sha256):
        raise NativeExtractionError('Counterpart differs from the recorded PDF digest')
    with open_document(raw_pdf, deadline=deadline, max_pdf_bytes=MAX_REVIEWED_PDF_BYTES) as document:
        candidate = document.extract(span.page, deadline=deadline)
        if candidate['state'] != 'native_candidate':
            raise NativeExtractionError('Counterpart native page is unresolved')
        words, literal = _span_words(candidate, span, 'Native counterpart span')
        png, render = render_ocr_region(document, span.page, span.bbox, deadline=deadline)
    return span.receipt() | {'candidate_sha256': digest(canonical(candidate)),
                             'method': candidate['method'], 'words': words, 'literal': literal,
                             'render_sha256': digest(png), 'render_geometry': render}


def _target_evidence(worker, task, evidence, previous, span, deadline):
    source_ocr = evidence[0]['ocr_candidate_sha256']
    if (not isinstance(previous, dict) or previous.get('method') != 'table-cell-replay'
            or previous.get('policy_revision') != 6 or previous.get('source_ocr_sha256') != source_ocr
            or previous.get('state') != 'unresolved' or previous.get('all_unread_regions_validated') is not False):
        raise NativeExtractionError('Counterpart audit requires the exact unresolved cell receipt')

    regions = page_regions(worker, task, evidence)
    receipts = previous.get('regions')
    if (not isinstance(receipts, list) or previous.get('region_count') != len(receipts)
            or len(receipts) != len(regions['unread'])
            or any(not isinstance(item, dict) or item.get('order') != word['order']
                   or item.get('bbox') != word['bbox'] or not isinstance(item.get('validation'), dict)
                   or item['validation'].get('state') not in ('validated', 'unresolved')
                   for item, word in zip(receipts, regions['unread']))):
        raise NativeExtractionError('Cell receipt differs from the exact unread region plan')
    width, height = regions['dimensions']
    words, literal = _span_words({'width': width, 'height': height, 'words': regions['words']},
                                 span, 'Target OCR span')
    remaining = {item['order'] for item in receipts if item['validation']['state'] == 'unresolved'}
    matched = remaining.intersection(word['order'] for word in words)
    if not matched:
        raise NativeExtractionError('Target span lacks a held word from the exact cell receipt')
    png, render = render_ocr_region(worker.document, span.page, span.bbox, deadline=deadline)
    target = span.receipt() | {'source_ocr_sha256': source_ocr, 'prior_review_sha256': digest(canonical(previous)),
                              'source_page_render_sha256': evidence[0]['render_sha256'],
                              'words': words, 'literal': literal,
                              'render_sha256': digest(png), 'render_geometry': render}
    return target, sorted(remaining), sorted(matched)


def audit_counterpart(worker, task, evidence, previous, target, counterpart, raw_pdf, *, source_url, deadline):
    """Reproduce the OCR checkpoint and return a comparison without altering extraction state."""
    if (not isinstance(target, PageSpan) or not isinstance(counterpart, PageSpan)
            or (target.sha256, target.page) != task[:2] or target.sha256 == counterpart.sha256
            or type(deadline) not in (int, float) or not isfinite(deadline) or deadline <= time.monotonic()):
        raise ValueError('Distinct bounded PDF spans and exact target task required')
    if not isinstance(source_url, str) or len(source_url) > 2048:
        raise ValueError('HTTPS counterpart source URL required')
    url = urlsplit(source_url)
    if url.scheme != 'https' or not url.hostname or url.username or url.password or not url.path or url.fragment:
        raise ValueError('HTTPS counterpart source URL required')
    native = _native_span(raw_pdf, counterpart, deadline)
    observed, remaining, matched = _target_evidence(worker, task, evidence, previous, target, deadline)
    return {'state': 'supporting_evidence', 'source_url': source_url,
            'authority_verified': False, 'page_approval': False,
            'target': observed, 'counterpart': native,
            'literal_matches': observed['literal'] == native['literal'],
            'numeric_tokens_match': _numeric_tokens(observed['literal'].split()) ==
                                    _numeric_tokens(native['literal'].split()),
            'raster_bytes_match': observed['render_sha256'] == native['render_sha256'],
            'remaining_held_orders': remaining, 'held_orders_in_span': matched}
