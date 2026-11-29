"""The official fetch with the reviewed publisher rules, and the publisher-aware single request."""
from functools import partial

from rebuild.listings import publisher_rules as rules
from rebuild.transport.fetch import ScopedFetch
from rebuild.transport.http import request
# Still imported from here by the uncommitted rebuild/listings/test_supplemental_archive.py.
from rebuild.transport.bodies import retain  # noqa: F401
from rebuild.transport.http import Response  # noqa: F401


def _one_request(url, method, body, headers, limit, deadline, *, contexts, idle_timeout=8, address_penalties=None, bounded_gzip=False):
    gzip_allowed, session_cookie = rules.request_options(url, method, headers, bounded_gzip)
    return request(url, method, body, headers, limit, deadline, contexts=contexts, idle_timeout=idle_timeout,
                   address_penalties=address_penalties, gzip_allowed=gzip_allowed, session_cookie=session_cookie)


class OfficialFetch(ScopedFetch):
    """Constrain a date scan to one reviewed root, its configured official hosts and the publisher rules."""

    def __init__(self, root, profile, directory, deadline, **options):
        super().__init__(root, profile, directory, deadline, rules=rules.RULES, **options)
        self.ciga_reader = rules.Ciga().applies(self)
        self.ba_imap_reader = rules.BahiaImap().applies(self)

    def _default_network(self, contexts, penalties):
        # Looked up at construction, so tests that patch range_http._one_request still take effect.
        return partial(_one_request, contexts=contexts, address_penalties=penalties)
