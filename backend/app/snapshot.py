"""Write a public-only catalog snapshot without publishing it externally."""
import fcntl
import json
import os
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
    return snapshot


def export_snapshot(repo: LocalRepository, path: str) -> dict:
    """Atomically replace the snapshot only when approved public records change."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with (target.parent / (target.name + '.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        items = [item for item in repo.public_records() if within_catalog_window(item['catalog_age'])]
        window = catalog_window()
        try:
            previous = json.loads(target.read_text(encoding='utf-8'))
        except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError):
            previous = None
        if (isinstance(previous, dict) and previous.get('items') == items
                and previous.get('catalog_window') == window and previous.get('last_published_at')):
            return previous
        snapshot = {'items': items, 'catalog_window': window,
                    'last_published_at': datetime.now(timezone.utc).isoformat()}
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
        return snapshot
