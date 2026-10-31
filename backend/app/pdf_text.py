"""Extract page-indexed PDF text with bounded subprocesses."""
import importlib.util
import os
import selectors
import shutil
import subprocess
import sys
import time


class ExtractionError(Exception):
    """Report a failed or unavailable PDF extraction."""


_PYPDF_RUNNER = '''
import sys
from pypdf import PdfReader
reader = PdfReader(sys.argv[1])
if reader.is_encrypted:
    raise ValueError("encrypted PDF")
for number in range(min(len(reader.pages), 1000)):
    text = reader.pages[number].extract_text() or ""
    sys.stdout.write(text.replace("\\f", " ") + "\\f")
'''


def _bounded_output(command: list[str]) -> bytes:
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    output = bytearray()
    deadline = time.monotonic() + 60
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
    """Extract up to 1,000 pages; report image-only PDFs without claiming OCR."""
    executable = shutil.which('pdftotext')
    if executable:
        command = [executable, '-layout', '-enc', 'UTF-8', '-f', '1', '-l', '1000', path, '-']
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
    indexed = [{'page': i, 'text': text.strip()} for i, text in enumerate(pages, 1) if text.strip()]
    status = 'extracted_partial' if len(pages) >= 1000 else 'extracted' if indexed else 'needs_ocr'
    return status, indexed
