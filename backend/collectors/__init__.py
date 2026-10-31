"""User-configured public source collection with explicit provenance and bounded work."""

from .sources import collect, collect_all
from .registry import collection_targets, collect_target, register_targets, target, validate_source

__all__ = ['collect', 'collect_all', 'collection_targets',
           'collect_target', 'register_targets', 'target', 'validate_source']
