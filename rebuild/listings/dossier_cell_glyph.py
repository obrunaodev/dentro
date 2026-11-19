"""Resolve an isolated zero/letter ambiguity through exact original glyph exemplars."""
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import ImageOps

from rebuild.listings.dossier_cell_line_ocr import _BLOCK_PROFILE, _block_lines
from rebuild.listings.dossier_extraction_page import _overlap
from rebuild.listings.dossier_glyph_pixels import EmbeddedGlyphs, glyph_receipt
from rebuild.listings.dossier_table_cells import _interior, _line_raster, _ruled_cell
from rebuild.listings.dossier_table_rows import _SCALE
from rebuild.native.adapter import _run
from rebuild.native.dossier_glyph_asset import read_glyph_asset
from rebuild.native.rapid_line import observe_line

_NUMERIC_WORD = re.compile(r'[0-9]+(?:[.,][0-9]+)?')
_MAX_CONTROL_BANDS = 6


def _digits(tokens):
    return [token for token in tokens if any(char.isdecimal() for char in token)]


def _center(box):
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _contains(box, center):
    return box[0] <= center[0] < box[2] and box[1] <= center[1] < box[3]


def _letter_word(words, location):
    if _digits(word['text'] for word in words):
        return None
    matches = [word for word in words[1:-1] if word['text'] == 'o' and _contains(word['bbox'], location)]
    return matches[0] if len(matches) == 1 else None


def _target(affected, literal, lines):
    zeros = [word for word in affected if word['text'] == '0']
    if len(zeros) != 1:
        return None
    zero = zeros[0]
    if _digits(word['text'] for word in affected if word is not zero) != _digits(literal.split()):
        return None
    matches = [(line, word) for line in lines for variant in line['observations']
               if variant.get('literal') == line['literal']
               and (word := _letter_word(variant['words'], _center(zero['bbox']))) is not None]
    if not matches or any(line is not matches[0][0] for line, _ in matches):
        return None
    return zero, *matches[0]


class CellGlyphProbe:
    """Check existing isolated cell candidates and retain all exact glyph evidence."""

    def __init__(self, document, page, raster, ocr):
        self.raster, self.gray, self.ocr = raster, raster.convert('L'), ocr
        image, self.asset = read_glyph_asset(document, page, deadline=ocr.deadline)
        self.glyphs = EmbeddedGlyphs(image, self.asset['placement'])
        self.bands = {}

    def certify(self, frame, affected, literal, lines):
        """Accept only one old standalone zero misread where raw glyph witnesses prove a letter."""
        target = _target(affected, literal, lines)
        if target is None:
            return {'issue': 'numeric_change_is_not_an_isolated_letter_candidate'}
        zero, line, word = target
        initial = {'embedded_asset': self.asset, 'original_word': zero, 'replacement_word': word}
        glyph = self.glyphs.isolated(self.glyphs.to_pixels(word['bbox']))
        if glyph is None:
            return initial | {'issue': 'target_glyph_is_not_isolated'}
        if not self.glyphs.same_original_glyph(zero['bbox'], glyph):
            return initial | {'issue': 'original_ocr_box_does_not_isolate_replacement_glyph'}
        source = self.raster.crop(line['source_band_pixels'])
        independent = observe_line(source, self.ocr.deadline)
        if not _independent_letter(independent, line['literal'], word['order']):
            return initial | {'issue': 'target_line_lacks_independent_letter_agreement'}
        evidence = initial | {'target': glyph_receipt(glyph), 'target_independent': independent}
        witnesses = self._letter_witnesses(frame, glyph, line['literal'])
        evidence['letter_witnesses'] = witnesses
        if len(witnesses) < 2:
            return evidence | {'issue': 'two_distinct_exact_letter_witnesses_required'}
        controls = self._digit_controls(frame, glyph)
        evidence['digit_controls'] = controls
        return evidence | _control_decision(controls)

    def _letter_witnesses(self, frame, glyph, target_literal):
        matches = self.glyphs.exact_matches(glyph)
        if matches is None:
            return []
        peers = {}
        for box in matches:
            if box == glyph[0]:
                continue
            pointbox = self.glyphs.to_points(box)
            candidate = self._line(pointbox, column=frame)
            if candidate is None:
                continue
            other_frame, line, independent = candidate
            if other_frame == frame or other_frame in peers or line.get('literal') != target_literal:
                continue
            for variant in line['observations']:
                if variant.get('literal') != line['literal']:
                    continue
                word = _letter_word(variant['words'], _center(pointbox))
                if word is None or not _independent_letter(independent, line['literal'], word['order']):
                    continue
                isolated = self.glyphs.isolated(self.glyphs.to_pixels(word['bbox']))
                if isolated == (box, glyph[1]):
                    peers[other_frame] = glyph_receipt(isolated) | {
                        'source_band_pixels': line['source_band_pixels'], 'word': word,
                        'covered_observation_sha256': variant['tsv_sha256'], 'independent': independent}
                    break
        return list(peers.values())

    def _line(self, box, *, column=None):
        # The raw template can be five pixels high. Search around its exact
        # physical position with one source-pixel guard to find the cell rules.
        sx, sy = self.glyphs.sx, self.glyphs.sy
        x0, y0, x1, y1 = box
        frame = _ruled_cell(self.gray, (x0 - sx, y0 - sy, x1 + sx, y1 + sy))
        if frame is None or column is not None and (frame[0], frame[2]) != (column[0], column[2]):
            return None
        left, top, right, bottom = _interior(frame)
        if not _contains((left * _SCALE, top * _SCALE, right * _SCALE, bottom * _SCALE), _center(box)):
            return None
        rgb, result = _line_raster(self.raster, frame)
        if result is None:
            return None
        rows, bands, _ = result
        center = _center(box)[1] / _SCALE - top
        index = next((i for i, band in enumerate(bands) if band[0] <= center < band[1]), None)
        if index is None:
            return None
        key = frame, index
        if key not in self.bands:
            first, end = bands[index]
            block = self.ocr._observe(rgb, (left, top), _BLOCK_PROFILE)
            words = _block_lines(block, bands, (left, top), rgb.width)[index]
            line = self.ocr._certify_band(rgb, rgb.convert('L'), rows, bands[index], (left, top), words)
            independent = line.get('independent')
            if independent is None:
                independent = observe_line(rgb.crop((0, first, rgb.width, end)), self.ocr.deadline)
            self.bands[key] = frame, line, independent
        return self.bands[key]

    def _digit_controls(self, frame, glyph):
        west, top, east, bottom = _interior(frame)
        seeds = [box for box in _digit_seeds(self.raster, self.ocr)
                 if box[0] > east * _SCALE and top * _SCALE <= _center(box)[1] < bottom * _SCALE]
        if len(seeds) > _MAX_CONTROL_BANDS:
            return []
        controls, seen = {}, set()
        for box in seeds:
            candidate = self._line(box)
            if candidate is None:
                continue
            _, line, independent = candidate
            key = line['source_band_pixels']
            if key in seen:
                continue
            seen.add(key)
            for word, contextual_scores in _numeric_words(line, independent, box):
                control = self.glyphs.terminal_digit(word['bbox'])
                if (control is None or control[0] in controls
                        or not _overlap(box, self.glyphs.to_points(control[0]))):
                    continue
                same_shape = self.glyphs.same_shape(glyph, control)
                isolated = None if same_shape else self._isolated_digit(control)
                if same_shape or isolated:
                    controls[control[0]] = glyph_receipt(control) | {
                        'word': word, 'source_band_pixels': key, 'independent': independent,
                        'contextual_last_digit_scores': contextual_scores,
                        'matches_target_shape': same_shape, 'isolated_digit': isolated}
        return list(controls.values())

    def _isolated_digit(self, glyph):
        source = ImageOps.expand(self.glyphs.image.crop(glyph[0]), border=2, fill='white')
        independent = observe_line(source, self.ocr.deadline)
        candidates = independent['observations']
        if (len({item['input_sha256'] for item in candidates}) != 3
                or any(item['literal'] != '0' or item['glyph_scores'][0] < .95 for item in candidates)):
            return None
        reads = [self.ocr._observe(source.convert('L'), (0, 0), (10, scale, 12, 0)) for scale in (2, 3)]
        if any(item['issues'] or len(item['words']) != 1 or item['words'][0]['text'] != '0'
               or item['words'][0]['confidence'] < 50 for item in reads):
            return None
        return {'white_padding_pixels': 2, 'independent': independent, 'tesseract': reads}


def _independent_letter(independent, literal, word_order):
    observations = independent.get('observations', [])
    words = literal.split()
    if not (len(observations) == 3 and words[word_order] == 'o'
            and len({item['input_sha256'] for item in observations}) == 3):
        return False
    index = sum(len(word) + 1 for word in words[:word_order])
    return all(item['literal'] == literal and item['glyph_scores'][index] >= .95 for item in observations)


def _control_decision(controls):
    if not controls:
        return {'issue': 'digit_shape_control_unresolved'}
    if any(control['matches_target_shape'] for control in controls):
        return {'issue': 'digit_and_letter_shapes_are_ambiguous'}
    return {'literal': 'o'}


def _numeric_words(line, independent, seed):
    observations = independent.get('observations', [])
    if len(observations) != 3 or len({item['input_sha256'] for item in observations}) != 3:
        return
    appearances = [item['literal'].split() for item in observations]
    for variant in line['observations']:
        if 'literal' not in variant:
            continue
        for word in variant['words']:
            i, text = word['order'], word['text']
            if (not _NUMERIC_WORD.fullmatch(text) or not text.endswith('0') or not _overlap(seed, word['bbox'])
                    or i >= min(map(len, appearances))):
                continue
            rivals = [words[i] for words in appearances]
            if all(_NUMERIC_WORD.fullmatch(other) and _digits_only(other) == _digits_only(text)
                   for other in rivals):
                scores = [item['glyph_scores'][_glyph_offset(words, i)]
                          for item, words in zip(observations, appearances)]
                yield word, scores


def _glyph_offset(words, word_index):
    return sum(len(word) + 1 for word in words[:word_index]) + len(words[word_index]) - 1


def _digits_only(text):
    return text.replace('.', '').replace(',', '')


def _digit_seeds(raster, ocr):
    with TemporaryDirectory(prefix='dentro-zero-seeds-') as directory:
        path = Path(directory) / 'page.png'
        raster.save(path, format='PNG')
        raw, _ = _run([ocr.tesseract, str(path), 'stdout', '-l', 'por+eng', '--psm', '6', 'makebox'],
                      ocr.deadline, 1024 * 1024, serial_omp=True)
    for row in raw.decode().splitlines():
        fields = row.split()
        if len(fields) != 6 or fields[0] != '0':
            continue
        x0, y0, x1, y1 = map(int, fields[1:5])
        if 0 <= x0 < x1 <= raster.width and 0 <= y0 < y1 <= raster.height:
            yield tuple(edge * _SCALE for edge in (x0, raster.height - y1, x1, raster.height - y0))
