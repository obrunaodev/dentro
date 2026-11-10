"""Recover scanned page text with bounded, CPU-only Portuguese OCR."""
import csv
import hashlib
import io
import json
import math
import os
import shutil
import tempfile
from pathlib import Path
from functools import lru_cache


def page_needs_ocr(text):
    """Identify absent, sparse, or damaged text layers before invoking OCR."""
    if not isinstance(text, str):
        raise ValueError('Invalid PDF page text')
    letters = sum(character.isalpha() for character in text)
    return letters < 40 or text.count('\ufffd') > max(3, len(text) // 100) or text.count('(cid:') > 3


def _recognized_lines(output):
    lines, confidences = {}, []
    try:
        # Tesseract writes literal quotes in TSV words; CSV quoting would merge
        # subsequent lines into one field and can exceed the parser's field limit.
        for row in csv.DictReader(io.StringIO(output.decode('utf-8')), delimiter='\t', quoting=csv.QUOTE_NONE):
            if any(not isinstance(row.get(field), str) for field in ('text', 'conf', 'page_num', 'block_num', 'par_num', 'line_num')):
                raise ValueError('Malformed OCR word data')
            text = row['text'].strip()
            confidence = float(row['conf'])
            if not math.isfinite(confidence) or not -1 <= confidence <= 100:
                raise ValueError('Invalid OCR confidence')
            if not text or confidence < 0:
                continue
            key = tuple(row[field] for field in ('page_num', 'block_num', 'par_num', 'line_num'))
            lines.setdefault(key, []).append(text)
            confidences.append(confidence)
    except csv.Error as error:
        raise ValueError('Malformed OCR word data: ' + str(error)) from error
    return '\n'.join(' '.join(words) for words in lines.values()), (sum(confidences) / len(confidences) if confidences else 0)


@lru_cache(maxsize=32)
def _file_digest(path, modified, size):
    # The stat values invalidate the digest when a private upload changes at the same path.
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def _recognize_image(engine, image, language, run):
    candidates = []
    for mode in ('3', '6', '11'):
        output = run([engine, image, 'stdout', '-l', language, '--psm', mode, 'tsv'])
        text, confidence = _recognized_lines(output)
        candidates.append((text, confidence))
        if confidence >= 75 and not page_needs_ocr(text):
            break
        # Short but confident text can be a legitimate sparse page; do not repeat it.
        if mode == '3' and confidence >= 90 and text.strip():
            break
    return max(candidates, key=lambda item: item[1] * min(40, sum(c.isalpha() for c in item[0])))


def recognize_page(path, page, run, cached_only=False):
    """Render and recognize one page, caching text by document content and OCR settings."""
    if not isinstance(path, str) or type(page) is not int or page < 1 or not callable(run) or type(cached_only) is not bool:
        raise ValueError('Invalid OCR page request')
    render, engine = shutil.which('pdftoppm'), shutil.which('tesseract')
    if not render or not engine:
        return None
    language = os.environ.get('DENTRO_OCR_LANGUAGES', 'por+eng')
    stamp = Path(path).stat()
    digest = _file_digest(path, stamp.st_mtime_ns, stamp.st_size)
    identity = hashlib.sha256(f'{digest}:{page}:{language}:v2'.encode()).hexdigest()
    root = Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'ocr-cache'
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    cached = root / (identity + '.json')
    if cached.exists():
        result = json.loads(cached.read_text())
        if not isinstance(result, dict) or not isinstance(result.get('text'), str) or not isinstance(result.get('confidence'), (float, int)):
            raise ValueError('Invalid cached OCR result')
        return {**result, 'cached': True}
    if cached_only:
        return None
    with tempfile.TemporaryDirectory(prefix='dentro-ocr-') as directory:
        prefix = str(Path(directory) / 'page')
        run([render, '-f', str(page), '-l', str(page), '-r', '300', '-scale-to', '5000', '-singlefile', '-png', path, prefix])
        text, confidence = _recognize_image(engine, prefix + '.png', language, run)
    result = {'text': text, 'confidence': round(confidence, 2)}
    fd, temporary = tempfile.mkstemp(dir=root)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(result, stream, ensure_ascii=False)
        os.replace(temporary, cached)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return {**result, 'cached': False}


def recognize_region(path, page, bounds, run, contextual=False):
    """OCR a bounded native-text region without hints about its expected contents."""
    if (not isinstance(path, str) or type(page) is not int or page < 1 or not callable(run)
            or type(contextual) is not bool or not isinstance(bounds, (tuple, list)) or len(bounds) != 4
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in bounds)):
        raise ValueError('Invalid OCR region')
    x, y, width, height = bounds
    if min(x, y) < 0 or not 0 < width <= 216 or not 0 < height <= 216:
        raise ValueError('OCR region exceeds bounds')
    render, engine = shutil.which('pdftoppm'), shutil.which('tesseract')
    if not render or not engine:
        return None
    language = os.environ.get('DENTRO_OCR_LANGUAGES', 'por+eng')
    context = min(2, (216 - width) / 2, (216 - height) / 2) if contextual else 0
    crop_x, crop_y = max(0, x - context), max(0, y - context)
    crop_right, crop_bottom = x + width + context, y + height + context
    with tempfile.TemporaryDirectory(prefix='dentro-ocr-region-') as directory:
        prefix = str(Path(directory) / 'region')
        pixels = [str(math.floor(crop_x * 600 / 72)), str(math.floor(crop_y * 600 / 72)),
                  str(math.ceil((crop_right - crop_x) * 600 / 72)), str(math.ceil((crop_bottom - crop_y) * 600 / 72))]
        run([render, '-f', str(page), '-l', str(page), '-r', '600', '-x', pixels[0], '-y', pixels[1],
             '-W', pixels[2], '-H', pixels[3], '-singlefile', '-png', path, prefix])
        candidates = []
        for mode in (('6',) if contextual else ('7', '6', '11')):
            output = run([engine, prefix + '.png', 'stdout', '-l', language, '--psm', mode, 'tsv'])
            if contextual:
                focus = (x * 600 / 72 - int(pixels[0]), y * 600 / 72 - int(pixels[1]), width * 600 / 72, height * 600 / 72)
                candidates.extend({**word, 'psm': mode} for word in _focused_words(output, focus))
            else:
                text, confidence = _recognized_lines(output)
                candidates.append({'text': text, 'confidence': round(confidence, 2), 'psm': mode})
    best = max(candidates, key=lambda item: item['confidence'] * min(40, sum(c.isalnum() for c in item['text'])),
               default={'text': '', 'confidence': 0})
    return {**best, 'candidates': candidates}


def _focused_words(output, focus):
    # Context helps OCR, but only a word located inside the original tight box
    # may corroborate its number; a nearby unrelated number must not do so.
    x, y, width, height = focus
    words = []
    try:
        rows = csv.DictReader(io.StringIO(output.decode('utf-8')), delimiter='\t', quoting=csv.QUOTE_NONE)
        for row in rows:
            text = row.get('text')
            if row.get('level') != '5' or not isinstance(text, str) or not text.strip():
                continue
            left, top, w, h = (int(row[key]) for key in ('left', 'top', 'width', 'height'))
            confidence = float(row['conf'])
            if min(left, top) < 0 or w <= 0 or h <= 0 or not math.isfinite(confidence) or not 0 <= confidence <= 100:
                continue
            overlap = max(0, min(x + width, left + w) - max(x, left)) * max(0, min(y + height, top + h) - max(y, top))
            if overlap / (w * h) >= .75:
                words.append({'text': text.strip(), 'confidence': round(confidence, 2)})
    except (csv.Error, UnicodeError, ValueError, TypeError, KeyError) as error:
        raise ValueError('Malformed contextual OCR word data') from error
    return words
