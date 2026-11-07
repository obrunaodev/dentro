"""Replay original captured browser/API evidence without inventing file URLs or legal identity."""
import base64
import copy
import gzip
import hashlib
import json
from pathlib import Path
import unittest
import tempfile
from unittest.mock import patch

from collectors.auxiliary_event_records import archive_captured_event, captured_event_record, replay_auxiliary_record
from collectors.browser_client import RenderedBody
from test_ingestion_auxiliary_api import recipe


def original_capture():
    descriptor, page, script, _, _ = recipe()
    path = Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-cgu-browser-capture.json'
    artifact = json.loads(path.read_text())
    raw = gzip.decompress(base64.b64decode(artifact['dom']['body']))
    report = artifact['capture']
    dom = RenderedBody(raw, {'url': descriptor['canonical_page_url'], 'representation': 'rendered_utf8',
        'sha256': hashlib.sha256(raw).hexdigest(), 'capture': report})
    archives = {'dom': 'auxiliary/' + hashlib.sha256(dom).hexdigest(), 'api': 'auxiliary/' + report['event']['sha256'],
                'shell': 'auxiliary/' + hashlib.sha256(page).hexdigest(), 'script': 'auxiliary/' + hashlib.sha256(script).hexdigest()}
    args = [descriptor, page, script, dom, report, artifact['request']['permission'], artifact['request']['capture'], archives]
    return args, artifact


class AuxiliaryRecordTest(unittest.TestCase):
    def test_actual_cgu_is_one_event_and_eight_observed_literal_publications(self):
        args, artifact = original_capture()
        record, receipt = captured_event_record(*args)
        self.assertEqual(len(record['observed_links']), 8)
        self.assertEqual([row['url'] for row in record['observed_links']],
            [row['observed_anchor_url'] for row in artifact['independently_matched_publication_variants']])
        self.assertIsNone(record['institution'])
        self.assertEqual(record['contest_metadata'], {'notice_id': None, 'lifecycle': None})
        self.assertEqual(receipt['url'], args[0]['canonical_page_url'])
        self.assertIn('?_=', receipt['auxiliary_proof']['api']['request_url'])
        self.assertNotIn('body_base64', json.dumps(record))
        self.assertEqual(len(receipt['auxiliary_map']), 1)

    def test_original_dom_and_api_are_archived_once_and_references_replay_actual_bytes(self):
        from collectors.archive import read_public_archive
        args, _ = original_capture()
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ', {
                'DENTRO_SOURCE_ARCHIVE': directory, 'DENTRO_DOWNLOAD_RESERVE_BYTES': '0'}):
            first = archive_captured_event('auxiliary', *args[:7])
            second = archive_captured_event('auxiliary', *args[:7])
            self.assertEqual(first, second)
            receipt = first[0]['listing_evidence']
            _, dom = read_public_archive(receipt['archive_key'], receipt['sha256'], 5 * 1024 * 1024)
            api = receipt['auxiliary_proof']['api']
            _, raw = read_public_archive(api['archive_key'], api['sha256'], 1024 * 1024)
            self.assertEqual(dom, args[3])
            self.assertEqual(raw, base64.b64decode(args[4]['event']['body_base64']))
            self.assertEqual(len(list((Path(directory) / '.objects').glob('[a-f0-9]' * 64))), 4)
            self.assertEqual(replay_auxiliary_record(first[0]), first)
            altered = copy.deepcopy(first[0])
            altered['observed_links'][0]['url'] = 'https://other.example.org/wrong.pdf'
            with self.assertRaisesRegex(ValueError, 'immutable original'):
                replay_auxiliary_record(altered)
            (Path(directory) / first[0]['listing_evidence']['auxiliary_proof']['original_script']['archive_key']).write_bytes(b'changed script')
            with self.assertRaisesRegex(ValueError, 'integrity mismatch'):
                replay_auxiliary_record(first[0])

    def test_changed_dom_missing_duplicate_or_mismatched_anchor_is_not_guessed(self):
        args, _ = original_capture()
        literal = b'Edital'
        for raw in (bytes(args[3]).replace(literal, b'OTHER'), bytes(args[3]) + bytes(args[3]), b'<html>No attachments</html>'):
            with self.subTest(size=len(raw)):
                changed = list(args)
                changed[3] = RenderedBody(raw, {**args[3].browser_evidence, 'sha256': hashlib.sha256(raw).hexdigest()})
                changed[7] = {**args[7], 'dom': 'auxiliary/' + hashlib.sha256(raw).hexdigest()}
                with self.assertRaisesRegex(ValueError, 'unique literal'):
                    captured_event_record(*changed)

    def test_navigation_anchors_neither_prove_nor_conflict_with_publications(self):
        from test_ingestion_auxiliary_heads import fixture_args
        entry = {'url': 'https://organizer.example.org/concursos/one', 'id': 'one',
            'authority_evidence': {'organizer_link_id': 'link', 'organizer_link_fingerprint': 'b' * 64}}
        with patch('test_ingestion_auxiliary_heads._authority_fingerprint', return_value='a' * 64):
            args = fixture_args(entry)
        anchor = b'<a href="/docs/opening.pdf">Edital de abertura</a>'
        for tag in ('nav', 'footer', 'header', 'aside', 'template'):
            with self.subTest(tag=tag):
                raw = bytes(args[3]).replace(b'</html>', b'<' + tag.encode() + b'>' + anchor + b'</' + tag.encode() + b'></html>')
                current = list(args)
                current[3] = RenderedBody(raw, {**args[3].browser_evidence, 'sha256': hashlib.sha256(raw).hexdigest()})
                current[7] = {**args[7], 'dom': 'auxiliary/' + hashlib.sha256(raw).hexdigest()}
                record, _ = captured_event_record(*current)
                self.assertEqual(len(record['observed_links']), 1)
                raw = b'<html><' + tag.encode() + b'>' + anchor + b'</' + tag.encode() + b'></html>'
                current[3] = RenderedBody(raw, {**args[3].browser_evidence, 'sha256': hashlib.sha256(raw).hexdigest()})
                current[7] = {**args[7], 'dom': 'auxiliary/' + hashlib.sha256(raw).hexdigest()}
                with self.assertRaisesRegex(ValueError, 'unique literal'):
                    captured_event_record(*current)

    def test_social_host_cannot_be_an_event_publication(self):
        from test_ingestion_auxiliary_heads import fixture_args
        entry = {'url': 'https://organizer.example.org/concursos/one', 'id': 'one',
            'authority_evidence': {'organizer_link_id': 'link', 'organizer_link_fingerprint': 'b' * 64}}
        with patch('test_ingestion_auxiliary_heads._authority_fingerprint', return_value='a' * 64):
            args = fixture_args(entry)
        raw = bytes(args[3]).replace(b'/docs/opening.pdf', b'https://www.youtube.com/opening.pdf')
        args[3] = RenderedBody(raw, {**args[3].browser_evidence, 'sha256': hashlib.sha256(raw).hexdigest()})
        args[7] = {**args[7], 'dom': 'auxiliary/' + hashlib.sha256(raw).hexdigest()}
        with self.assertRaisesRegex(ValueError, 'public HTTPS'):
            captured_event_record(*args)

    def test_unqualified_dom_script_or_archive_receipt_is_rejected(self):
        args, _ = original_capture()
        for position, replacement in ((3, bytes(args[3])), (7, {**args[7], 'api': 'private/not-a-digest'})):
            changed = list(args)
            changed[position] = replacement
            with self.subTest(position=position), self.assertRaises(ValueError):
                captured_event_record(*changed)
        changed = list(args)
        changed[4] = copy.deepcopy(args[4])
        changed[4]['script']['sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'script differs'):
            captured_event_record(*changed)

    def test_clock_and_observed_numeric_cachebuster_do_not_reset_semantic_identity(self):
        args, _ = original_capture()
        original, _ = captured_event_record(*args)
        altered = list(args)
        altered[4] = copy.deepcopy(args[4])
        altered[4]['event']['checked_at'] += 1
        for key in ('request_url', 'final_url'):
            altered[4]['event'][key] = args[0]['endpoint_url'] + '?_=12345'
        altered[3] = RenderedBody(bytes(args[3]), {**args[3].browser_evidence, 'capture': altered[4]})
        current, _ = captured_event_record(*altered)
        self.assertEqual(current['record_locator'], original['record_locator'])
        self.assertNotEqual(current['listing_evidence']['auxiliary_proof']['api'], original['listing_evidence']['auxiliary_proof']['api'])


if __name__ == '__main__':
    unittest.main()
