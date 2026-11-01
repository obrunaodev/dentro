"""Share expensive coverage scans across requests without sharing mutable responses."""
from copy import deepcopy
import os
from threading import Lock
from time import monotonic
from typing import Callable
from weakref import WeakKeyDictionary

from .repository import LocalRepository


class CollectionCoverageCache:
    """Cache repository coverage and source status for sixty seconds with one reader at a time."""
    def __init__(self, ttl_seconds: float = 60, clock: Callable[[], float] = monotonic):
        if ttl_seconds <= 0:
            raise ValueError('Coverage cache duration must be positive')
        self._ttl, self._clock = ttl_seconds, clock
        self._lock, self._entries = Lock(), WeakKeyDictionary()

    def read(self, repo: LocalRepository) -> tuple[dict, list[dict]]:
        """Return an isolated coverage/status pair, joining concurrent scans for the same repository."""
        if os.environ.get('DENTRO_STORED_COVERAGE') == '1':
            from .catalog_metrics import stored_metrics
            return stored_metrics(repo)
        with self._lock:
            entry = self._entries.get(repo)
            if entry is None or self._clock() >= entry[0]:
                value = deepcopy((repo.collection_coverage(), repo.source_status()))
                entry = (self._clock() + self._ttl, value)
                self._entries[repo] = entry
            return deepcopy(entry[1])
