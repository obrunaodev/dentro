"""Read immutable public evidence using the same archive identities accepted by the writer."""
import hashlib
import os
from pathlib import Path
import re


class ArchiveEvidenceUnavailable(ValueError):
    """Archived official bytes are missing, unreadable or fail their stored hash."""


def validate_archive_key(key, digest):
    """Accept an existing source archive alias while rejecting private paths and traversal."""
    if (not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest)
            or not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}/' + digest, key)):
        raise ValueError('Invalid immutable public archive locator')
    return key


def read_public_archive(key, digest, limit):
    """Read size-bounded digest-verified bytes only inside the configured public archive partition."""
    validate_archive_key(key, digest)
    if type(limit) is not int or not 1 <= limit <= 25 * 1024 * 1024:
        raise ValueError('Invalid public archive read limit')
    root = Path(os.environ.get('DENTRO_SOURCE_ARCHIVE', str(Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'source-archive'))).resolve()
    path = (root / key).resolve()
    if not path.is_relative_to(root):
        raise ValueError('Public archive exceeds its permitted boundary')
    try:
        if not 1 <= path.stat().st_size <= limit:
            raise ArchiveEvidenceUnavailable('Public archive exceeds its permitted boundary')
        with path.open('rb') as handle:
            body = handle.read(limit + 1)
    except OSError as error:
        raise ArchiveEvidenceUnavailable('Public archive bytes unavailable') from error
    if len(body) > limit or hashlib.sha256(body).hexdigest() != digest:
        raise ArchiveEvidenceUnavailable('Public archive integrity mismatch')
    return path, body
