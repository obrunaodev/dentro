"""Corroborate each cell line with independent bounded OCR layouts."""
import io
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageOps

from rebuild.institutions.source import digest
from rebuild.listings.dossier_cell_independent import independent_agreement
from rebuild.listings.dossier_table_rows import _SCALE, _line_tokens
from rebuild.native.ocr import CONFIGURATION, DPI, MAX_TSV_BYTES, _run, _tools, _words
from rebuild.native.rapid_line import observe_line

_LINE_PROFILES = ((7, 1, 12, 2), (7, 2, 10, 0), (7, 3, 10, 0), (7, 4, 12, 0))
_BLOCK_PROFILE = (6, 1, 14, 2)


class CellLineOCR:
    """Read exact line and block crops with recorded preprocessing and geometry."""

    def __init__(self, deadline, *, independent=False):
        tools, self.versions = _tools(deadline)
        self.tesseract, self.deadline = tools['tesseract'], deadline
        self.independent = independent

    def _observe(self, image, origin, profile):
        mode, scale, padding, threshold = profile
        if scale != 1:
            image = image.resize((image.width * scale, image.height * scale), Image.Resampling.BICUBIC)
        prepared = ImageOps.expand(image, border=padding, fill='white')
        buffer = io.BytesIO()
        prepared.save(buffer, format='PNG')
        raster = buffer.getvalue()
        with TemporaryDirectory(prefix='dentro-cell-ocr-') as directory:
            path = Path(directory) / 'input.png'
            path.write_bytes(raster)
            raw, _ = _run([self.tesseract, str(path), 'stdout', '-l', CONFIGURATION['languages'],
                           '--psm', str(mode), '--dpi', str(DPI * scale), '-c', 'tessedit_do_invert=0',
                           '-c', f'thresholding_method={threshold}', 'tsv'],
                          self.deadline, MAX_TSV_BYTES, serial_omp=True)
        transform = {'crop_pixels': [edge * scale - padding for edge in origin],
                     'cropped_pixel_width': prepared.width, 'cropped_pixel_height': prepared.height}
        words, issues = _words(raw, transform, _SCALE / scale, _SCALE / scale)
        configuration = {'psm': mode, 'dpi': DPI * scale, 'source_scale': scale, 'padding_pixels': padding,
                         'thresholding_method': threshold, 'invert': False}
        return {'input_sha256': digest(raster), 'tsv_sha256': digest(raw), 'configuration': configuration,
                'words': words, 'issues': issues}

    def certify(self, image, rows, bands, *, origin):
        """Bind text to source bands and report every competing recognition."""
        gray = image.convert('L')
        block = self._observe(image, origin, _BLOCK_PROFILE)
        block_lines = _block_lines(block, bands, origin, gray.width)
        lines = [self._certify_band(image, gray, rows, band, origin, anchor)
                 for band, anchor in zip(bands, block_lines)]
        return {'tool_versions': self.versions, 'languages': CONFIGURATION['languages'],
                'block': block, 'lines': lines}

    def _certify_band(self, original, gray, rows, band, origin, block_words):
        left, top = origin
        first, end = band
        source = gray.crop((0, first, gray.width, end))
        bounds = left, top + first, left + gray.width, top + end
        variants = [self._observe(source, bounds[:2], profile) for profile in _LINE_PROFILES]
        for variant in variants:
            tokens = _line_tokens(variant['words']) if not variant['issues'] else None
            if tokens is None:
                variant['issue'] = 'cell_line_tokens_unresolved'
            elif not _covers_line(variant['words'], rows, band, bounds, pixel_edges=True):
                variant['issue'] = 'cell_line_geometry_or_coverage_unresolved'
            else:
                variant['literal'] = ' '.join(tokens)
        block_tokens = _line_tokens(block_words)
        receipt = {'source_band_pixels': bounds, 'observations': variants,
                   'block_word_orders': [word['order'] for word in block_words]}
        literals = [item['literal'] for item in variants if 'literal' in item]
        block = ' '.join(block_tokens) if block_tokens else None
        if len(set(literals)) > 1 or (block and literals and block != literals[0]):
            issue = 'cell_line_readings_conflict'
        elif len(literals) < 2 or block is None:
            issue = 'cell_line_lacks_independent_coverage'
        else:
            literal = literals[0]
            if self.independent and _short_label_disputed(literal, variants):
                ink = [x for y in range(first, end) for x in rows[y]]
                # Isolate the complete ink span so neighboring cell rules
                # do not drive verification of a short, disputed label.
                crop = (max(0, min(ink) - 4), first, min(gray.width, max(ink) + 5), end)
                return self._independent_line(original.crop(crop),
                                              receipt | {'issue': 'short_cell_label_has_competing_readings',
                                                         'independent_crop_pixels': crop}, literals, block)
            return receipt | {'literal': literal}
        receipt['issue'] = issue
        if self.independent and literals:
            return self._independent_line(original.crop((0, first, gray.width, end)), receipt, literals, block)
        return receipt

    def _independent_line(self, source, receipt, literals, block):
        try:
            candidate = observe_line(source, self.deadline)
        except (OSError, ValueError) as error:
            return receipt | {'independent': {'issue': 'independent_cell_ocr_unavailable', 'detail': str(error)[:240]}}
        decision = independent_agreement(candidate['observations'], literals, block)
        receipt['independent'] = candidate | {'qualification': decision}
        if 'literal' in decision:
            receipt['initial_issue'] = receipt.pop('issue')
            receipt['literal'] = decision['literal']
        return receipt


def _short_label_disputed(literal, variants):
    if len(literal) > 4 or not literal.isalpha():
        return False
    return any(len(item['words']) == 1 and not item['issues'] and item['words'][0]['confidence'] >= 50
               and item['words'][0]['text'] != literal for item in variants)


def _block_lines(block, bands, origin, width):
    lines = [[] for _ in bands]
    if block['issues']:
        return lines
    left, top = origin
    last = 0
    for word in block['words']:
        x0, y0, x1, y1 = _pixels(word)
        if not left <= x0 < x1 <= left + width:
            return [[] for _ in bands]
        matching = [i for i, (start, end) in enumerate(bands)
                    if top + start <= (y0 + y1) / 2 < top + end
                    and min(y1, top + end) - max(y0, top + start) >= .6 * (y1 - y0)]
        if len(matching) != 1 or matching[0] < last:
            return [[] for _ in bands]
        last = matching[0]
        lines[last].append(word)
    return lines


def _pixels(word):
    return tuple(round(edge / _SCALE, 4) for edge in word['bbox'])


def _edge_owner(x, y, boxes, owned):
    # Rescaled OCR may place an edge inside a source pixel. Admit only
    # intersecting pixels attached to ink already owned by the same word.
    candidates = [index for index, (left, top, right, bottom) in enumerate(boxes)
                  if left < x + 1 and x < right and top < y + 1 and y < bottom]
    if len(candidates) != 1:
        return False
    return any(owned.get((x + dx, y + dy)) == candidates[0]
               for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)))


def _covers_line(words, rows, band, bounds, *, pixel_edges=False):
    left, first, right, end = bounds
    boxes = [_pixels(word) for word in words]
    if (any(not (left <= x0 < x1 <= right and first <= y0 < y1 <= end) for x0, y0, x1, y1 in boxes)
            or any(a[2] > b[0] for a, b in zip(boxes, boxes[1:]))):
        return False
    # Map source-pixel centers to the unscaled rectangles returned by the OCR.
    owned, fringe = {}, []
    for y in range(*band):
        py = first + y - band[0]
        for x in rows[y]:
            px = left + x
            for i, (x0, y0, x1, y1) in enumerate(boxes):
                if x0 <= px + .5 < x1 and y0 <= py + .5 < y1:
                    owned[px, py] = i
                    break
            else:
                if not pixel_edges:
                    return False
                fringe.append((px, py))
    return len(set(owned.values())) == len(words) and all(
        _edge_owner(x, y, boxes, owned) for x, y in fringe)
