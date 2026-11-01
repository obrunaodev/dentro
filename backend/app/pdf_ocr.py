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
    for row in csv.DictReader(io.StringIO(output.decode('utf-8')), delimiter='\t'):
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
    return '\n'.join(' '.join(words) for words in lines.values()), (sum(confidences) / len(confidences) if confidences else 0)


@lru_cache(maxsize=32)
def _file_digest(path, modified, size):
    # The stat values invalidate the digest when a private upload changes at the same path.
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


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
    identity = hashlib.sha256(f'{digest}:{page}:{language}:v1'.encode()).hexdigest()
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
        output = run([engine, prefix + '.png', 'stdout', '-l', language, '--psm', '3', 'tsv'])
    text, confidence = _recognized_lines(output)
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
