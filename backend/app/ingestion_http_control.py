"""Coordinate public request pacing and publisher cooldowns across ingestion workers."""
import math
import time
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError
from urllib.parse import urlsplit

from collectors.request_deadline import bounded_public_requests, public_request_control
from .ingestion_storage import transaction
from .job_queue import LeaseLost, verify_lease


class HostBackpressure(RuntimeError):
    """A shared publisher is occupied or has requested a retry delay."""

    def __init__(self, host, delay):
        self.delay = max(1, min(3600, math.ceil(delay)))
        super().__init__('Publisher request waiting: ' + host)


class PublisherRequests:
    """Hold one bounded host reservation and space requests without database locks during I/O."""

    def __init__(self, repo, job, clock=time.time, sleep=time.sleep):
        if (not isinstance(job, dict) or not isinstance(job.get('id'), str)
                or not isinstance(job.get('lease_token'), str) or not callable(clock) or not callable(sleep)):
            raise ValueError('Invalid publisher request owner')
        self.repo, self.job, self.clock, self.sleep = repo, job, clock, sleep
        self.owner = job['id'] + ':' + job['lease_token']
        self.hosts = set()

    def reserve(self, url):
        """Reserve before spending a candidate budget or creating a fetch execution."""
        host = _host(url)
        now = self.clock()
        with transaction(self.repo) as db:
            verify_lease(db, self.job)
            db.execute('INSERT INTO ingestion_http_hosts(host) VALUES (?) ON CONFLICT DO NOTHING', (host,))
            suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
            row = db.execute('SELECT * FROM ingestion_http_hosts WHERE host=?' + suffix, (host,)).fetchone()
            if row['blocked_until'] > now:
                raise HostBackpressure(host, row['blocked_until'] - now)
            if row['owner'] != self.owner:
                if row['owner'] is not None and row['lease_until'] > now:
                    raise HostBackpressure(host, min(5, row['lease_until'] - now))
                if row['next_at'] > now:
                    raise HostBackpressure(host, row['next_at'] - now)
            # The longest existing HTTP deadline is 120s plus 2s termination grace.
            # A crashed worker cannot release its reservation early while its child runs.
            db.execute('UPDATE ingestion_http_hosts SET owner=?,lease_until=? WHERE host=?',
                       (self.owner, now + 150, host))
        self.hosts.add(host)
        return host

    @contextmanager
    def request(self, url, timeout):
        """Pace every bounded HTTP call, including anonymous token requests."""
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 120:
            raise ValueError('Invalid publisher request timeout')
        host = self.reserve(url)
        with self.repo.connection() as db:
            row = db.execute('SELECT next_at FROM ingestion_http_hosts WHERE host=?', (host,)).fetchone()
        delay = row['next_at'] - self.clock()
        if delay > 1:
            raise HostBackpressure(host, delay)
        if delay > 0:
            self.sleep(delay)
        with transaction(self.repo) as db:
            verify_lease(db, self.job)
            row = db.execute('SELECT owner FROM ingestion_http_hosts WHERE host=?', (host,)).fetchone()
            if row['owner'] != self.owner:
                raise LeaseLost('Publisher reservation was reclaimed')
            db.execute('UPDATE ingestion_http_hosts SET next_at=?,lease_until=? WHERE host=? AND owner=?',
                       (self.clock() + 1, self.clock() + timeout + 5, host, self.owner))
        try:
            yield
        except HTTPError as error:
            delay = _retry_delay(error, self.clock())
            if delay is not None:
                with transaction(self.repo) as db:
                    db.execute('''UPDATE ingestion_http_hosts SET blocked_until=CASE WHEN blocked_until>?
                        THEN blocked_until ELSE ? END WHERE host=? AND owner=?''',
                        (self.clock() + delay, self.clock() + delay, host, self.owner))
            raise

    def release(self):
        """Release only this execution's reservations, retaining pacing and cooldown state."""
        if not self.hosts:
            return
        with transaction(self.repo) as db:
            for host in sorted(self.hosts):
                db.execute('UPDATE ingestion_http_hosts SET owner=NULL,lease_until=0 WHERE host=? AND owner=?',
                           (host, self.owner))


@contextmanager
def ingestion_http_scope(repo, job):
    """Share request admission between ingestion and publisher registry maintenance."""
    registry_jobs = {'source_validation', 'coverage', 'discovery', 'institution_discovery',
                     'official_directory', 'source_repair', 'source_assessment'}
    if not job['kind'].startswith('ingestion_') and job['kind'] not in registry_jobs:
        yield
        return
    control = PublisherRequests(repo, job)
    token = public_request_control.set(control)
    try:
        with bounded_public_requests():
            yield
    finally:
        public_request_control.reset(token)
        control.release()


def reserve_publisher(url):
    """Preflight a network operation before changing its durable processing budget."""
    control = public_request_control.get()
    if control is not None:
        control.reserve(url)


def _host(url):
    if not isinstance(url, str):
        raise ValueError('Invalid publisher URL')
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.port not in (None, 443):
        raise ValueError('Publisher requests require public HTTPS')
    return parsed.hostname.encode('idna').decode('ascii').lower().removesuffix('.')


def _retry_delay(error, now):
    if error.code not in (429, 503):
        return None
    value = next((value for key, value in error.headers.items() if key.lower() == 'retry-after'), None) if error.headers is not None else None
    if value is None:
        return 60 if error.code == 429 else None
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        try:
            instant = parsedate_to_datetime(value)
            if instant.tzinfo is None:
                return 60
            seconds = instant.timestamp() - now
        except (TypeError, ValueError, OverflowError):
            return 60
    return max(1, min(3600, seconds))
