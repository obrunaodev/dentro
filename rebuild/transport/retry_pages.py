"""Resume a bounded public listing walk from its own acquisition receipts."""
from datetime import datetime, timedelta, timezone
import re


class RetryPages(dict):
    """Keep same-observation public GET responses separate from the live request cache."""

    def __init__(self, receipts=(), gaps=()):
        super().__init__()
        self.captures = {}
        # A failed transport has no bytes to reuse. A pending edition can have a perfectly valid HTTP 200.
        blocked = {gap.get('url') for gap in gaps if not str(gap.get('reason', '')).startswith('transport_')}
        blocked.update(gap['calendar_url'] for gap in gaps if 'calendar_url' in gap)
        now = datetime.now(timezone.utc)
        for row in receipts:
            headers = row.get('replay_headers')
            if (row.get('url') in blocked or row.get('method') != 'GET' or row.get('status') != 200 or type(headers) is not dict
                    or set(headers) - {'content-type', 'content-length', 'content-encoding'}
                    or not re.fullmatch('[0-9a-f]{64}', row.get('sha256') or '')
                    or type(row.get('bytes')) is not int or row['bytes'] <= 0):
                continue
            try:
                captured = datetime.fromisoformat(row['retrieved_at'])
            except (ValueError, TypeError, KeyError):
                continue
            if captured.tzinfo is None or not now - timedelta(days=1) <= captured <= now:
                continue
            key = (row['url'], row['parent'])
            # A changing page must be fetched again to establish which listing to follow.
            prior = self.captures.setdefault(key, row)
            if prior is None or (prior['sha256'], prior['replay_headers']) != (row['sha256'], headers):
                self.captures[key] = None
