from importlib import import_module
import inspect
import json
from pathlib import Path
import unittest

from rebuild.infra.layers import ORDER, layer
from rebuild.listings.date_range import PORTAL_READERS


class PortalReaders(unittest.TestCase):
    def test_each_reader_accepts_the_arguments_the_table_passes(self):
        for protocol, reader in PORTAL_READERS.items():
            with self.subTest(protocol=protocol):
                function = getattr(import_module(f'rebuild.listings.{reader.module}'), reader.function)
                inspect.signature(function).bind(*reader.positional, **dict.fromkeys(reader.keywords))

    def test_readers_sit_at_or_below_date_range(self):
        # The table imports readers by name, so the import-layer test cannot see these edges.
        limit = ORDER.index(layer('rebuild.listings.date_range'))
        for protocol, reader in PORTAL_READERS.items():
            with self.subTest(protocol=protocol):
                self.assertLessEqual(ORDER.index(layer(f'rebuild.listings.{reader.module}')), limit)

    def test_every_configured_protocol_has_a_reader(self):
        configured = json.loads(Path(__file__).with_name('range_sources.json').read_text())['profiles']
        protocols = {profile['protocol'] for profile in configured.values() if 'protocol' in profile}
        self.assertEqual(sorted(protocols - set(PORTAL_READERS)), [])


if __name__ == '__main__':
    unittest.main()
