"""Extract bounded Docling batches with persistent page-level layout evidence."""
import gzip
from contextlib import redirect_stdout
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

from pypdf import PdfReader

from .pdf_text import ExtractionError, _bounded_output


def extract_layout_pdf(path):
    """Resume configured layout batches without loading Docling in the API or crawler process."""
    if not isinstance(path, str) or not path:
        raise ValueError('Invalid layout PDF path')
    source = Path(path)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    total = len(PdfReader(path).pages)
    root = Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'layout-cache' / (digest + '-v1')
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    missing = [page for page in range(1, total + 1) if not (root / f'{page}.json.gz').exists()]
    if missing:
        batch = int(os.environ.get('DENTRO_LAYOUT_BATCH_PAGES', '2'))
        if not 1 <= batch <= 16:
            raise ValueError('Invalid layout page batch size')
        start, end = missing[0], min(total, missing[0] + batch - 1)
        if os.environ.get('DENTRO_LAYOUT_PERSISTENT') == '1':
            result = convert_pages(path, start, end)
        else:
            raw = _bounded_output([sys.executable, '-m', 'app.layout_text', path, str(start), str(end)], timeout=240)
            result = json.loads(raw)
        if not isinstance(result, list) or {page.get('page') for page in result} != set(range(start, end + 1)):
            raise ExtractionError('Layout engine returned invalid page boundaries')
        for page in result:
            if not isinstance(page.get('text'), str) or not isinstance(page.get('layout'), dict):
                raise ExtractionError('Layout engine returned invalid text evidence')
            fd, temporary = tempfile.mkstemp(dir=root)
            try:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(gzip.compress(json.dumps(page, ensure_ascii=False).encode()))
                os.replace(temporary, root / f"{page['page']}.json.gz")
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
    pages = []
    for number in range(1, total + 1):
        cache = root / f'{number}.json.gz'
        if cache.exists():
            with gzip.open(cache, 'rb') as stream:
                raw = stream.read(10 * 1024 * 1024 + 1)
            if len(raw) > 10 * 1024 * 1024:
                raise ExtractionError('Layout page cache exceeded its size limit')
            page = json.loads(raw)
            if page.get('page') != number or not isinstance(page.get('text'), str):
                raise ExtractionError('Invalid cached layout page')
            pages.append(page)
    return ('extracted' if len(pages) == total else 'extracted_partial'), pages


def convert_pages(path, start, end):
    """Load the optional extraction runtime only inside a document worker."""
    from .layout_engine import convert_pages as convert
    return convert(path, start, end)


if __name__ == '__main__':
    # Third-party model diagnostics must never become part of the JSON transport.
    with redirect_stdout(sys.stderr):
        result = convert_pages(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]))
    print(json.dumps(result, ensure_ascii=False))
