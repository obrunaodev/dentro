"""Ensure retained source data can only reach the qualified reader for its registry entry."""
from pathlib import Path
import unittest

from rebuild.institutions.source import canonical, digest
from rebuild.catalog.act_intake import _evidence


class IntakeBoundaryTests(unittest.TestCase):
    def verify(self, payload, ordinal):
        return _evidence(payload, digest(canonical(payload)), ordinal, Path('.'))

    def test_missing_or_negative_offset_is_withheld(self):
        for index in (-1, 0, True):
            with self.subTest(index=index), self.assertRaisesRegex(ValueError, 'act missing'):
                self.verify({'official_acts': []}, index)

    def test_unknown_authority_cannot_select_its_own_verifier(self):
        url, sha = 'https://example.invalid/edital.pdf', 'c' * 64
        payload = {'root': {'id': 'unqualified-directory'}, 'adapter': 'portal',
                   'protocol': 'institution-active-index',
                   'official_acts': [{'source': {'url': url, 'document_digest': sha}}],
                   'requests': [{'url': url, 'sha256': sha, 'method': 'GET', 'status': 200}]}
        with self.assertRaisesRegex(ValueError, 'No qualified official act verifier'):
            self.verify(payload, 0)
