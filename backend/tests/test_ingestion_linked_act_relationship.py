"""Replay exact archived relationship evidence without granting document ownership."""
import base64
import copy
import gzip
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.ingestion_inspection_cpu import inspect_page
from app.ingestion_linked_act_relationship import linked_homologation, replay_linked_homologation
from app.ingestion_storage import identity
from collectors.archive import ArchiveEvidenceUnavailable
from collectors.html_encoding import encoding_evidence


class LinkedActRelationshipTest(unittest.TestCase):
    def setUp(self):
        artifact = json.loads((Path(__file__).resolve().parents[2] /
                               'docs/verification/ingestion-v2-cefet-canary.json').read_text())
        self.receipt = artifact['requests'][1]
        self.body = gzip.decompress(base64.b64decode(self.receipt['body']))
        self.assertEqual(hashlib.sha256(self.body).hexdigest(), self.receipt['sha256'])
        self.archive = tempfile.TemporaryDirectory()
        self.addCleanup(self.archive.cleanup)
        env = patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': self.archive.name})
        env.start()
        self.addCleanup(env.stop)
        self.context, self.link = self.make_context(self.body)

    def make_context(self, body):
        digest = hashlib.sha256(body).hexdigest()
        archive_dir = Path(self.archive.name) / 'inspection_pages'
        archive_dir.mkdir(exist_ok=True)
        (archive_dir / digest).write_bytes(body)
        url = self.receipt['requested_url']
        selector = {'html_tag': 'main', 'title_tag': 'h2'}
        result = inspect_page(body, url, selector)
        link = next(item for item in result['links'] if 'Edital 213/2025 (DOU)' in item['title'])
        definition = {'config': {'document': selector}}
        inspection = {'url': url, 'sha256': digest, 'archive_key': f'inspection_pages/{digest}',
                      'selector': selector, 'encoding_evidence': encoding_evidence(body),
                      'reader_revision': 3, 'definition_hash': identity(definition), **result}
        return {'source_id': 'source', 'record_key': 'record', 'record_revision': 1,
                'reader_revision': 3, 'record': {'url': url}, 'definition': definition,
                'inspection': inspection}, link

    def test_actual_archived_page_proves_exact_link_and_replays_context(self):
        proof = linked_homologation(self.context, '02/2024', self.link)
        self.assertIsNotNone(proof)
        self.assertEqual(proof['inspection_sha256'], self.receipt['sha256'])
        self.assertEqual(proof['literal'], self.link['literal'])
        self.assertEqual(proof['url'], self.link['url'])
        self.assertIn('regido pelo Edital Geral de Concurso Público nº 02/2024', proof['paragraph'])
        self.assertTrue(proof['paragraph_locator'])
        self.assertTrue(proof['attachment_locator'])
        self.assertTrue(replay_linked_homologation(self.context, '2/2024', self.link, proof))
        changed = copy.deepcopy(self.context)
        changed['record_revision'] += 1
        self.assertFalse(replay_linked_homologation(changed, '2/2024', self.link, proof))
        self.assertIsNone(linked_homologation(self.context, '6/2024', self.link))

    def test_rejects_wrong_link_or_reader_and_detects_archive_tampering(self):
        altered = copy.deepcopy(self.link)
        altered['url'] = altered['url'].replace('213', '214')
        self.assertIsNone(linked_homologation(self.context, '2/2024', altered))
        changed = copy.deepcopy(self.context)
        changed['reader_revision'] += 1
        self.assertIsNone(linked_homologation(changed, '2/2024', self.link))
        path = Path(self.archive.name) / self.context['inspection']['archive_key']
        path.write_bytes(self.body + b'changed')
        with self.assertRaises(ArchiveEvidenceUnavailable):
            linked_homologation(self.context, '2/2024', self.link)

    def test_changed_paragraph_and_ambiguous_second_act_fail_closed(self):
        wrong = self.body.replace(b'02/2024 e suas retifica', b'06/2024 e suas retifica', 1)
        context, link = self.make_context(wrong)
        self.assertIsNone(linked_homologation(context, '2/2024', link))
        start = self.body.index(b'<p style="text-align: justify;">', self.body.index(b'24/04/2025'))
        end = self.body.index(b'</p>', self.body.index(b'Edital 213/2025 (DOU)', start)) + len(b'</p>')
        second = self.body[start:end].replace(b'213', b'214')
        duplicate = self.body[:end] + second + self.body[end:]
        context, link = self.make_context(duplicate)
        self.assertIsNone(linked_homologation(context, '2/2024', link))


if __name__ == '__main__':
    unittest.main()
