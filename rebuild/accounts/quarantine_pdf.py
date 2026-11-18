"""Validate complete replayable fixture PDFs in a bounded child process."""
from pathlib import Path
import re
import resource
import subprocess
import sys
import time


def validate_spooled_pdf(file, deadline):
    """Require a parseable unencrypted PDF before handing bytes to S3."""
    file.seek(0)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('Quarantine validation deadline exceeded')
    try:
        result = subprocess.run([sys.executable, '-I', str(Path(__file__).resolve())], stdin=file,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={}, timeout=remaining)
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError('Quarantine validation deadline exceeded') from exc
    if result.returncode != 0:
        raise ValueError('A complete unencrypted PDF is required')


def _validate():
    # PDF objects can expand during parsing even when transport bytes are bounded.
    resource.setrlimit(resource.RLIMIT_AS, (384 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (2, 2))
    from pypdf import PdfReader

    source = sys.stdin.buffer
    if not re.match(rb'%PDF-(?:1\.[0-7]|2\.0)(?:\r\n|\r|\n)', source.read(16)):
        return 1
    size = source.seek(0, 2)
    source.seek(max(0, size - 1024))
    if not re.search(rb'(?:^|[\r\n])%%EOF[\x00\t\n\f\r ]*\Z', source.read(1024)):
        return 1
    source.seek(0)
    reader = PdfReader(source, strict=True)
    return 1 if reader.is_encrypted or not reader.pages else 0


if __name__ == '__main__':
    sys.exit(_validate())
