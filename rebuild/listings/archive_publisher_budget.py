"""Pace historical CIGA requests across its portal, redirects and PDF storage."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from functools import partial
import os
from pathlib import Path
import time

from rebuild.listings.archive_catchup import BudgetFetch, PublisherDeferred, ZONE
from rebuild.listings.range_http import MIB

HOUR_REQUESTS = 640
DAY_REQUESTS = 2000
DAY_BYTES = 768 * MIB
SPACING = 1.0
TABLE = 'public.dentro_iaia_archive_ciga_request'


def _cooldown(value, now):
    if value and value.isascii() and value.isdecimal() and len(value) <= 12:
        return now + max(900, int(value))
    if value:
        try:
            stamp = parsedate_to_datetime(value)
            if stamp.tzinfo:
                return max(now + 900, stamp.timestamp())
        except (ValueError, TypeError, OverflowError):
            pass
    return now + 900


class PublisherBudget:
    """Charge every attempted network hop before it starts, including across worker restarts."""

    def __init__(self, db):
        self.db = db

    def status(self, seconds, requests, byte_count):
        """Return a reason to defer before a bounded unit could compete with current discovery."""
        now = time.time()
        midnight = datetime.fromtimestamp(now, ZONE).replace(hour=0, minute=0, second=0, microsecond=0)
        hour, day, charged = self.db.execute(f'''SELECT count(*) FILTER (WHERE started_at>=to_timestamp(%s)),
            count(*) FILTER (WHERE started_at>=%s), coalesce(sum(charged_bytes) FILTER (WHERE started_at>=%s),0)
            FROM {TABLE} WHERE started_at>=to_timestamp(%s)''',(now-3600,midnight,midnight,
                                                                min(now-3600,midnight.timestamp()))).fetchone()
        resume, = self.db.execute(f'SELECT max(resume_after) FROM {TABLE}').fetchone()
        if resume and resume.timestamp() > now:
            return 'publisher_backoff'
        if hour+requests > HOUR_REQUESTS or day+requests > DAY_REQUESTS or charged+byte_count > DAY_BYTES:
            return 'publisher_budget'
        daily, = self.db.execute("""SELECT EXISTS (SELECT 1 FROM public.dentro_iaia_source_recheck_schedule
            WHERE enabled AND target#>>'{profile,protocol}'='ciga-entity-daily' AND (
                (lease_token IS NOT NULL AND leased_until>clock_timestamp()) OR (
                due_day<=((clock_timestamp()+make_interval(secs=>%s)) AT TIME ZONE 'America/Sao_Paulo')::date
                AND available_at<=clock_timestamp()+make_interval(secs=>%s))))""",(seconds,seconds)).fetchone()
        return 'daily_priority' if daily else None

    def fetch(self, *args, **kwargs):
        """Apply the shared traffic ledger to every network transfer in the original reader."""
        if directory := os.getenv('DENTRO_CIGA_DISCOVERY_BODIES'):
            from rebuild.listings.archive_signed_edition import SignedEditionFetch

            return SignedEditionFetch(*args, publisher=self, discovery_bodies=Path(directory), **kwargs)
        fetch = BudgetFetch(*args, **kwargs)
        fetch.network = partial(self._request, fetch.network)
        return fetch

    def _request(self, network, url, method, body, headers, limit, deadline, **options):
        last, = self.db.execute(f'SELECT max(started_at) FROM {TABLE}').fetchone()
        wait = max(0, last.timestamp() + SPACING - time.time()) if last else 0
        if time.monotonic()+wait >= deadline:
            raise PublisherDeferred('publisher_spacing_deadline')
        time.sleep(wait)
        reason = self.status(max(1, int(deadline-time.monotonic())+1), 1, limit)
        if reason:
            raise PublisherDeferred(reason)
        # A crash or a failed transfer keeps its full allowance charged.
        key, = self.db.execute(f'INSERT INTO {TABLE}(charged_bytes) VALUES (%s) RETURNING started_at',(limit,)).fetchone()
        response = network(url, method, body, headers, limit, deadline, **options)
        until = _cooldown(response.headers.get('retry-after'), time.time()) if response.status in (429,503) else None
        self.db.execute(f'UPDATE {TABLE} SET charged_bytes=%s,http_status=%s,resume_after=to_timestamp(%s) WHERE started_at=%s',
                            (len(response.raw),response.status,until,key))
        if until:
            raise PublisherDeferred('publisher_backoff')
        return response
