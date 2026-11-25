"""Enroll missing exact publisher routes within a bounded daily pass."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from rebuild.listings.daily_store import EnrollmentWindow
from rebuild.listings.publisher_schedule_batch import READERS, _candidates


class RegistrySweep:
    """Advance the daily registry cursor while keeping reader jobs eligible between pages."""

    def __init__(self):
        self.day = None
        self.after = {}
        self.next_at = None

    def advance(self, connection, now):
        """Return only newly enrolled schedules and actionable qualification failures."""
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise ValueError('The scheduler clock must include its time zone')
        day = now.astimezone(ZoneInfo('America/Sao_Paulo')).date()
        if day != self.day:
            self.day, self.next_at = day, now
            self.after = dict.fromkeys(READERS, ('', ''))
        if now < self.next_at or not self.after:
            return
        self.next_at = now + timedelta(minutes=1)
        enrolled, held = {}, []
        for name, after in tuple(self.after.items()):
            qualification, enroll = READERS[name]
            candidates = _candidates(connection, qualification, day, 8, after)
            window = EnrollmentWindow(now, 4 * 3600)
            for scope, url in candidates:
                # A broken proof remains in the registry for requalification. Do not stall other issuers.
                try:
                    keys = enroll(connection, scope, day, 1, only_url=url, window=window)
                    if len(keys) != 1:
                        raise ValueError('Route no longer qualifies')
                except (KeyError, ValueError) as error:
                    held.append({'scope': scope, 'url': url, 'reason': str(error)[:180]})
                else:
                    enrolled[name] = enrolled.get(name, 0) + 1
                self.after[name] = (scope, url)
            if len(candidates) < 8:
                del self.after[name]
        if enrolled or held:
            return {'registry_enrollment': enrolled, 'held': held}
