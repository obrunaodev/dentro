"""Read finite native PDF batches in a bounded process without loading a model."""
import json
import os
import selectors
import signal
import subprocess
import sys
import time
import hashlib
import re
from pathlib import Path

from .pdf_text import ExtractionError


def archived_pdf_path(document):
    """Resolve only digest-verified public PDF bytes within the existing archive partition."""
    if (not isinstance(document, dict) or document.get('media_type') != 'application/pdf'
            or not isinstance(document.get('sha256'), str) or not re.fullmatch('[a-f0-9]{64}', document['sha256'])
            or not isinstance(document.get('archive_key'), str)
            or not re.fullmatch('[a-z0-9_]+/' + document['sha256'], document['archive_key'])):
        raise ValueError('Invalid archived public PDF')
    root = Path(os.environ.get('DENTRO_SOURCE_ARCHIVE', str(Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'source-archive'))).resolve()
    path = (root / document['archive_key']).resolve()
    if not path.is_relative_to(root) or not 1 <= path.stat().st_size <= 25 * 1024 * 1024:
        raise ValueError('Archived PDF exceeds its permitted boundary')
    body = path.read_bytes()
    if not body.startswith(b'%PDF-') or b'%%EOF' not in body[-16384:] or hashlib.sha256(body).hexdigest() != document['sha256']:
        raise ExtractionError('Archived PDF failed integrity validation')
    return str(path)


def native_batch(path, first=1, count=8, timeout=120, preview=False):
    """Read at most eight physical pages while preserving results completed before timeout."""
    if (not isinstance(path, str) or not path or type(first) is not int or first < 1
            or type(count) is not int or not 1 <= count <= 8 or type(preview) is not bool
            or type(timeout) not in (int, float) or not 0 < timeout <= 120
            or preview and (first != 1 or count != 1 or timeout > 30)):
        raise ValueError('Invalid native extraction batch')
    result = run_page_process([sys.executable, '-m', 'app.ingestion_pdf', path, str(first), str(count)], timeout)
    return {**result, 'coverage': 'preview' if preview else 'page_batch', 'complete': result['complete'] and not preview}


def run_page_process(command, timeout):
    """Enforce a hard process-group deadline and retain validated streamed page packets."""
    if (not isinstance(command, list) or not command or any(not isinstance(part, str) or not part for part in command)
            or type(timeout) not in (int, float) or not 0 < timeout <= 120):
        raise ValueError('Invalid bounded page process')
    controlled = bool(os.environ.get('DENTRO_CONTROLLED_TURN'))
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=not controlled)
    deadline, buffer, packets, consumed, timed_out = time.monotonic() + timeout, b'', [], 0, False
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    timed_out = True
                    break
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk:
                    break
                consumed += len(chunk)
                if consumed > 10 * 1024 * 1024:
                    raise ExtractionError('Native page packets exceed 10 MiB')
                buffer += chunk
                while b'\n' in buffer:
                    line, buffer = buffer.split(b'\n', 1)
                    packets.append(json.loads(line))
        if not timed_out:
            try:
                process.wait(timeout=max(.001, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                timed_out = True
        if not timed_out and (process.returncode != 0 or buffer):
            raise ExtractionError('Native PDF batch failed or returned an incomplete packet')
    except (OSError, ValueError, UnicodeError) as error:
        raise ExtractionError('Native PDF batch returned invalid output') from error
    finally:
        if controlled:
            if process.returncode is None:
                process.kill()
                process.wait(timeout=10)
        else:
            _terminate_group(process)
        process.stdout.close()
    return _page_result(packets, timed_out)


def _terminate_group(process):
    if process.returncode is None:
        # Do not signal a PID after reaping it; the operating system may already have reused it.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=10)


def _page_result(packets, timed_out):
    if not packets or not isinstance(packets[0], dict) or type(packets[0].get('total_pages')) is not int:
        raise ExtractionError('Native PDF batch returned no physical page count')
    total, first = packets[0]['total_pages'], packets[0].get('first_page')
    if total < 1 or type(first) is not int or not 1 <= first <= total:
        raise ExtractionError('Invalid physical page count')
    pages = packets[1:]
    if len(pages) > 8 or any(not isinstance(page, dict) or type(page.get('page')) is not int or page['page'] != first + index
            or not isinstance(page.get('text'), str) or not isinstance(page.get('validation'), dict)
            or type(page['validation'].get('accepted')) is not bool for index, page in enumerate(pages)):
        raise ExtractionError('Invalid or out-of-order native page packet')
    following = first + len(pages)
    if following > total + 1:
        raise ExtractionError('Native pages exceed the physical document')
    return {'pages': pages, 'total_pages': total, 'next_page': following if following <= total else None,
            'timed_out': timed_out, 'complete': first == 1 and following > total and not timed_out
            and all(page['validation']['accepted'] for page in pages)}


def _emit(packet):
    print(json.dumps(packet, ensure_ascii=False, allow_nan=False), flush=True)


def _extract(path, first, count):
    from pypdf import PdfReader
    from .document_quality import page_quality
    from .document_stages import native_evidence
    from .pdf_text import native_pdf_page
    reader = PdfReader(path)
    if reader.is_encrypted:
        raise ExtractionError('Encrypted PDFs require separate handling')
    total = len(reader.pages)
    _emit({'total_pages': total, 'first_page': first})
    for number in range(first, min(total + 1, first + count)):
        page = native_pdf_page(path, number)
        physical = reader.pages[number - 1]
        if not page['text'].strip() and physical.get('/Contents') is None:
            page['blank_confirmed'] = True
        page['native_verification'] = native_evidence(physical, page['text'])
        page['validation'] = page_quality(page, 'native')
        _emit(page)


if __name__ == '__main__':
    _extract(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]))
