"""Bound download growth while preserving extraction capacity and original evidence."""
import os
from pathlib import Path
import shutil


def collection_pressure(repo, contest_only=False):
    """Report whether collectors must yield without consuming their failure retry budget."""
    if type(contest_only) is not bool:
        raise ValueError('Invalid download budget scope')
    root = Path(os.environ.get('DENTRO_SOURCE_ARCHIVE',
                str(Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'source-archive')))
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    reserve = int(os.environ.get('DENTRO_DOWNLOAD_RESERVE_BYTES', str(2 * 1024 ** 3)))
    maximum = int(os.environ.get('DENTRO_MAX_PENDING_DOCUMENTS', '5000'))
    if reserve < 0 or maximum < 1:
        raise ValueError('Invalid download storage budget')
    with repo.connection() as db:
        query = ("SELECT COUNT(DISTINCT e.archive_key) AS count FROM extraction_documents e JOIN workspace_documents d ON d.archive_key=e.archive_key WHERE e.status NOT IN ('extracted','scope_excluded')"
                 if contest_only else "SELECT COUNT(*) AS count FROM extraction_documents WHERE status NOT IN ('extracted','scope_excluded')")
        pending = db.execute(query).fetchone()['count']
    free = shutil.disk_usage(root).free
    reason = 'archive_disk_reserve' if free < reserve + 25 * 1024 ** 2 else 'pending_document_budget' if pending >= maximum else None
    return {'paused': reason is not None, 'reason': reason, 'pending_documents': pending,
            'maximum_pending_documents': maximum, 'free_bytes': free, 'reserve_bytes': reserve}
