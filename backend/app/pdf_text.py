"""Extract page-indexed PDF text with bounded subprocesses."""
import importlib.util
import os
import selectors
import shutil
import subprocess
import sys
import time

from .pdf_ocr import page_needs_ocr, recognize_page


class ExtractionError(Exception):
    """Report a failed or unavailable PDF extraction."""


_PYPDF_RUNNER = '''
import sys
from pypdf import PdfReader
reader = PdfReader(sys.argv[1])
if reader.is_encrypted:
    raise ValueError("encrypted PDF")
for number in range(len(reader.pages)):
    text = reader.pages[number].extract_text() or ""
    sys.stdout.write(text.replace("\\f", " ") + "\\f")
'''


def _bounded_output(command: list[str], timeout=60) -> bytes:
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    output = bytearray()
    deadline = time.monotonic() + timeout
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise ExtractionError('Não foi possível extrair o PDF no tempo permitido.')
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk:
                    break
                output.extend(chunk)
                if len(output) > 10 * 1024 * 1024:
                    raise ExtractionError('O texto extraído excede 10 MiB.')
        if process.wait(timeout=max(0.01, deadline - time.monotonic())) != 0:
            raise ExtractionError('Não foi possível extrair o texto do PDF.')
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ExtractionError('Não foi possível extrair o PDF no tempo permitido.') from exc
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        process.stdout.close()
    return bytes(output)


def extract_pdf(path: str) -> tuple[str, list[dict]]:
    """Extract page-indexed text and recover sparse pages with bounded CPU OCR."""
    return _recover_pages(path, [page['text'] for page in native_pdf_pages(path)])


def native_pdf_page(path: str, number: int) -> dict:
    """Extract one physical page with bounded Poppler output and no OCR or model loading."""
    if not isinstance(path, str) or not path or type(number) is not int or number < 1:
        raise ValueError('Invalid PDF page')
    executable = shutil.which('pdftotext')
    if executable is None:
        raise ExtractionError('Single-page extraction requires Poppler')
    output = _bounded_output([executable, '-f', str(number), '-l', str(number), '-layout', '-enc', 'UTF-8', path, '-'])
    return {'page': number, 'text': output.decode('utf-8', errors='replace').strip(), 'extraction_method': 'native'}


def native_pdf_pages(path: str) -> list[dict]:
    """Read the native text layer without invoking OCR or loading document models."""
    if not isinstance(path, str) or not path:
        raise ValueError("Invalid PDF path")
    executable = shutil.which('pdftotext')
    if executable:
        command = [executable, '-layout', '-enc', 'UTF-8', path, '-']
    elif importlib.util.find_spec('pypdf'):
        command = [sys.executable, '-X', 'utf8', '-c', _PYPDF_RUNNER, path]
    else:
        raise ExtractionError('Extração indisponível: pdftotext ou pypdf não está instalado.')
    try:
        output = _bounded_output(command)
    except OSError as exc:
        raise ExtractionError('Não foi possível iniciar a extração do PDF.') from exc
    pages = output.decode('utf-8', errors='replace').split('\f')
    if pages and not pages[-1].strip():
        pages.pop()
    return [{'page': number, 'text': text.strip(), 'extraction_method': 'native'}
            for number, text in enumerate(pages, 1)]


def _recover_pages(path, pages):
    indexed, unresolved, attempted = [], False, 0
    deadline = time.monotonic() + 180
    for number, original in enumerate(pages, 1):
        text, metadata = original.strip(), {}
        if page_needs_ocr(text):
            result = None
            cached_only = attempted >= 20 or time.monotonic() >= deadline
            try:
                result = recognize_page(path, number, lambda command: _bounded_output(command,
                    timeout=min(60, max(.1, deadline - time.monotonic()))), cached_only=cached_only)
                if not result or not result['cached']:
                    attempted += 1
            except (OSError, ValueError, ExtractionError):
                # Keep the native layer and explicitly report partial extraction on OCR failure.
                attempted += 1
                result = None
            if result and sum(character.isalpha() for character in result['text']) >= 10 and result['confidence'] >= 45:
                if len(result['text']) >= len(text) or not text or '(cid:' in text or '\ufffd' in text:
                    text = result['text']
                    method = 'ocr'
                else:
                    method = 'text_layer'
                metadata = {'extraction_method': method, 'ocr_confidence': result['confidence']}
            else:
                unresolved = True
        if text:
            indexed.append({'page': number, 'text': text, **metadata})
    status = 'needs_ocr' if not indexed else 'extracted_partial' if unresolved else 'extracted'
    return status, indexed
