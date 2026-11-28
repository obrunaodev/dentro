"""Store public response bodies by digest with atomic owner-only writes."""
import os
from pathlib import Path
import tempfile

from rebuild.core.encoding import digest
from rebuild.transport.spool import PdfSpool


def retain(directory, raw):
    """Store one immutable public body by digest using an atomic owner-only write."""
    key = digest(raw)
    retain_chunks(directory, key, (raw,))
    return key


def retain_pdf(directory, spool, deadline):
    """Retain an already verified PDF spool without loading it into memory."""
    if not isinstance(spool, PdfSpool):
        raise ValueError('Verified public PDF spool required')
    retain_chunks(directory, spool.content_digest, spool.chunks(deadline))


def retain_chunks(directory, key, chunks):
    path = directory / key
    if not path.exists():
        temporary = tempfile.NamedTemporaryFile(dir=directory, prefix='.partial-', delete=False)
        try:
            with temporary:
                for chunk in chunks:
                    temporary.write(chunk)
                temporary.flush()
                os.fsync(temporary.fileno())
            os.link(temporary.name, path)
            descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        except FileExistsError:
            pass
        finally:
            Path(temporary.name).unlink()
