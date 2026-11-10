"""Write a public-only catalog snapshot without publishing it externally."""
import fcntl
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .repository import LocalRepository
from .catalog_window import catalog_window, within_catalog_window


def read_snapshot(path: str) -> dict:
    """Read the last local publication, or an empty unpublished catalog."""
    try:
        snapshot = json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'items': [], 'last_published_at': None}
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError('Snapshot inválido.') from exc
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get('items'), list) or not isinstance(snapshot.get('last_published_at'), str):
        raise ValueError('Snapshot inválido.')
    if 'content_sha256' in snapshot:
        if not isinstance(snapshot.get('catalog_window'), dict):
            raise ValueError('Snapshot window is missing')
        content = {key: snapshot[key] for key in ('items', 'catalog_window')}
        digest = hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
        if digest != snapshot['content_sha256']:
            raise ValueError('Snapshot integrity verification failed')
    return snapshot


def _write_snapshot(target, snapshot):
    fd, temp_path = tempfile.mkstemp(prefix='.' + target.name + '.', dir=target.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as output:
            os.fchmod(output.fileno(), 0o644)
            json.dump(snapshot, output, ensure_ascii=False, separators=(',', ':'))
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp_path, target)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def _prune_generations(target, retained):
    pattern = re.compile(re.escape(target.stem) + r'\.[a-f0-9]{24}' + re.escape(target.suffix))
    generations = sorted((path for path in target.parent.iterdir() if pattern.fullmatch(path.name)),
                         key=lambda path: path.stat().st_mtime_ns, reverse=True)
    for path in generations[retained:]:
        path.unlink(missing_ok=True)


def export_snapshot(repo: LocalRepository, path: str, records: list[dict] | None = None, *, replay_fenced: bool = False) -> dict:
    """Atomically replace the snapshot only when approved public records change."""
    if replay_fenced:
        return _export_snapshot(repo, path, records)
    # Legacy/manual exporters do not apply the scoped replay mask. Serialize
    # their write with replay start and refuse it while any mask is required.
    from .ingestion_replay_guard import replay_read_lock
    from .ingestion_routes import RouteChanged
    with replay_read_lock(repo) as db:
        pending = db.execute('''SELECT 1 FROM gazette_replay_events event JOIN catalog_state catalog ON catalog.id=1
            WHERE event.state<>'complete' OR event.required_published_revision IS NULL
               OR catalog.published_revision<event.required_published_revision LIMIT 1''').fetchone()
        if pending is not None:
            raise RouteChanged('Unfiltered snapshot export is disabled during gazette replay')
        from .page_validation_publication import validation_review_pending
        if validation_review_pending(db):
            raise RouteChanged('Unfiltered snapshot export is disabled during validation replay')
        return _export_snapshot(repo, path, records)


def _export_snapshot(repo, path, records):
    target = Path(path)
    retained = int(os.environ.get('DENTRO_CATALOG_GENERATIONS', '20'))
    if not 2 <= retained <= 1000:
        raise ValueError('Invalid catalog generation retention')
    target.parent.mkdir(parents=True, exist_ok=True)
    with (target.parent / (target.name + '.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        items = [item for item in (repo.public_records() if records is None else records)
                 if within_catalog_window(item['catalog_age'])]
        window = catalog_window()
        try:
            previous = read_snapshot(str(target)) if target.exists() else None
        except ValueError:
            previous = None
        if (isinstance(previous, dict) and previous.get('items') == items
                and previous.get('catalog_window') == window and previous.get('last_published_at')
                and previous.get('snapshot_id') and previous.get('content_sha256')):
            return previous
        content = {'items': items, 'catalog_window': window}
        digest = hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
        published = datetime.now(timezone.utc).isoformat()
        generation = hashlib.sha256((digest + published).encode()).hexdigest()[:24]
        snapshot = {**content, 'last_published_at': published, 'content_sha256': digest,
                    'snapshot_id': generation, 'previous_snapshot_id': previous.get('snapshot_id') if previous else None,
                    'item_count': len(items), 'snapshot_file': target.stem + '.' + generation + target.suffix}
        immutable = target.parent / snapshot['snapshot_file']
        _write_snapshot(immutable, snapshot)
        if read_snapshot(str(immutable)) != snapshot:
            raise ValueError('Published generation failed verification')
        # Switch the public catalog only after its complete immutable generation is durable and verified.
        _write_snapshot(target, snapshot)
        _prune_generations(target, retained)
        return snapshot
