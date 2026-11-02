"""Coordinate external discovery requests across workers without blocking worker threads."""
import time
from datetime import timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit


class ProviderCoolingDown(OSError):
    """Carry a durable retry time when another worker already reserved the provider."""
    def __init__(self, retry_at):
        self.retry_at = retry_at
        super().__init__('Discovery provider is cooling down until ' + str(retry_at))


def reserve_provider(repo, provider, now=None):
    """Atomically reserve one host-wide request slot shared by every discovery process."""
    if not isinstance(provider, dict) or not isinstance(provider.get('url'), str):
        raise ValueError('Invalid discovery provider')
    instant = int(time.time()) if now is None else now
    interval = provider.get('minimum_interval_seconds', 60)
    if type(interval) is not int or not 1 <= interval <= 86400:
        raise ValueError('Invalid provider request interval')
    key = urlsplit(provider['url']).hostname
    with repo.connection() as db:
        row = db.execute('''INSERT INTO discovery_provider_state(provider_key,next_allowed_at,updated_at)
            VALUES (?,?,?) ON CONFLICT(provider_key) DO UPDATE SET
            next_allowed_at=excluded.next_allowed_at,updated_at=excluded.updated_at
            WHERE discovery_provider_state.next_allowed_at<=? RETURNING provider_key''',
            (key, instant + interval, instant, instant)).fetchone()
        if row is None:
            due = db.execute('SELECT next_allowed_at FROM discovery_provider_state WHERE provider_key=?', (key,)).fetchone()
            raise ProviderCoolingDown(due['next_allowed_at'])
    return key


def record_provider_response(repo, key, status, retry_after=None, reason=None, now=None):
    """Persist shared HTTP diagnostics and honor Retry-After without sleeping a worker."""
    if not isinstance(key, str) or type(status) is not int:
        raise ValueError('Invalid provider response')
    instant = int(time.time()) if now is None else now
    with repo.connection() as db:
        row = db.execute('SELECT failures,next_allowed_at FROM discovery_provider_state WHERE provider_key=?', (key,)).fetchone()
        failures = 0 if status == 200 else row['failures'] + 1
        due = row['next_allowed_at']
        if status in (429, 503):
            due = max(due, instant + min(3600, 300 * 2 ** min(failures - 1, 4)), _retry_time(retry_after, instant))
        db.execute('''UPDATE discovery_provider_state SET failures=?,next_allowed_at=?,last_status=?,last_error=?,updated_at=?
            WHERE provider_key=?''', (failures, due, status, reason, instant, key))
    return due


def _retry_time(value, now):
    if not isinstance(value, str):
        return now
    if value.strip().isdigit():
        return now + min(int(value.strip()), 86400)
    try:
        parsed = parsedate_to_datetime(value)
        return min(int(parsed.replace(tzinfo=timezone.utc).timestamp() if parsed.tzinfo is None else parsed.timestamp()), now + 86400)
    except (TypeError, ValueError, OverflowError):
        return now
