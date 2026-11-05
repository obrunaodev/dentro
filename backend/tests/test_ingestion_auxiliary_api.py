"""Exercise opt-in auxiliary transport primitives; shared worker/current-head integration is deferred."""
import base64
import copy
import gzip
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import Mock

from collectors.auxiliary_api import fetch_event, parse_event, qualify_script, validate_descriptor
from collectors.http_cache import _ResponseBody
from app.ingestion_auxiliary_context import require_auxiliary_parent
from app.ingestion_authority import _authority_fingerprint
from app.ingestion_routes import RouteChanged
from app.source_registry import SourceRegistry
from test_ingestion_organizer_acquisition import AcquisitionAssertions
import test_ingestion_contracts as contracts

ARTIFACT = Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-cgu-canary.json'


def captured(row):
    body = gzip.decompress(base64.b64decode(row['body']))
    assert hashlib.sha256(body).hexdigest() == row['sha256']
    return _ResponseBody(body, row['http_evidence'])


def changed(body, raw):
    return _ResponseBody(raw, {**body.http_evidence, 'sha256': hashlib.sha256(raw).hexdigest()})


def recipe():
    receipt = json.loads(ARTIFACT.read_text())
    page = captured(receipt['requests'][1])
    script = captured(receipt['observed_application_asset'])
    response = captured(receipt['exact_event_api'])
    descriptor = {'version': 1, 'canonical_page_url': receipt['requests'][1]['requested_url'],
        'endpoint_url': receipt['exact_event_api']['requested_url'], 'route_key': 'cgu_26_affc',
        'event_key': 'CGU_26_AFFC', 'event_key_comparison': 'ascii_casefold', 'event_key_pointer': '/eventoURL',
        'title_pointer': '/eventoNomeCompleto', 'publications_pointer': '/arquivosEdital',
        'publication_fields': {'title': '/descricaoArquivo', 'file_literal': '/nomeArquivo', 'date_literal': '/dataArquivo'},
        'page_sha256': hashlib.sha256(page).hexdigest(),
        'script': {'url': receipt['observed_application_asset']['requested_url'], 'sha256': hashlib.sha256(script).hexdigest(),
                   'endpoint_literal': 'https://apis.cebraspe.org.br/cebraspe/eventos'},
        'parent': {'registry_id': 'unqualified-fixture', 'authority_fingerprint': 'a' * 64,
                   'organizer_link_id': 'unqualified-fixture', 'organizer_link_fingerprint': 'b' * 64}}
    return descriptor, page, script, response, receipt


class AuxiliaryTransportTest(unittest.TestCase):
    def test_original_cgu_is_one_unconfirmed_event_with_eight_separate_literal_variants(self):
        descriptor, page, script, response, receipt = recipe()
        io = Mock(return_value=response)
        output = fetch_event(descriptor, page, script, io)
        io.assert_called_once_with(descriptor['endpoint_url'], permission={'roots': [], 'exact': [descriptor['endpoint_url']]}, timeout=15, limit=1024 * 1024)
        self.assertEqual(len(output['publication_variants']), 8)
        self.assertEqual([row['file_literal'] for row in output['publication_variants']],
                         [row['file'] for row in receipt['independent_expected']['attachment_variants']])
        self.assertEqual(output['event']['canonical_page_url'], descriptor['canonical_page_url'])
        self.assertEqual(output['response_receipt']['url'], descriptor['endpoint_url'])
        self.assertEqual(output['event']['legal_identity'], 'unconfirmed')
        self.assertEqual(output['event']['lifecycle'], 'unconfirmed')
        self.assertEqual(output['file_permissions'], [])
        self.assertFalse(json.loads(response)['isInscricaoAberta'])
        self.assertEqual(json.loads(response)['eventoStatus'], 'Abertura')

    def test_changed_page_script_or_unobserved_script_prevents_fetch(self):
        descriptor, page, script, _, _ = recipe()
        for target, replacement in [('page', changed(page, page + b'changed')), ('script', changed(script, script + b'changed'))]:
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, 'bytes changed'):
                fetch_event(descriptor, replacement if target == 'page' else page,
                            replacement if target == 'script' else script, Mock())
        altered = copy.deepcopy(descriptor)
        altered['script']['url'] = 'https://other.example.org/application.js'
        with self.assertRaises(ValueError):
            qualify_script(altered, page, script)

    def test_nonpublic_endpoint_and_route_mismatch_are_rejected_before_io(self):
        descriptor, page, script, _, _ = recipe()
        for url in ('https://127.0.0.1/event', 'https://user:secret@example.org/event', 'https://api.example.org/event?token=secret', 'http://api.example.org/event'):
            altered = copy.deepcopy(descriptor)
            altered['endpoint_url'] = url
            io = Mock()
            with self.subTest(url=url), self.assertRaises(ValueError):
                fetch_event(altered, page, script, io)
            io.assert_not_called()
        descriptor['event_key'] = 'OTHER_EVENT'
        with self.assertRaisesRegex(ValueError, 'canonical route'):
            validate_descriptor(descriptor)

    def test_nonfinite_clock_or_json_number_is_rejected_at_transport_boundary(self):
        descriptor, _, _, response, _ = recipe()
        for clock in (float('nan'), float('inf'), float('-inf'), 0, -1, True):
            altered = _ResponseBody(response, {**response.http_evidence, 'checked_at': clock})
            with self.subTest(clock=clock), self.assertRaises(ValueError):
                parse_event(descriptor, altered)
        for number in (float('nan'), float('inf'), float('-inf')):
            value = json.loads(response)
            value['unrelatedMetric'] = number
            with self.assertRaisesRegex(ValueError, 'Non-finite'):
                parse_event(descriptor, changed(response, json.dumps(value).encode()))

    def test_cached_304_preserves_truthful_status_and_requires_current_full_check(self):
        descriptor, _, _, response, _ = recipe()
        checked = response.http_evidence['checked_at']
        receipt = {**response.http_evidence, 'status': 304, 'schema': 1, 'full_checked_at': checked - 1}
        output = parse_event(descriptor, _ResponseBody(response, receipt))
        self.assertEqual(output['response_receipt']['status'], 304)
        for changes in ({'full_checked_at': checked + 1}, {'full_checked_at': checked - 86401},
                        {'full_checked_at': float('nan')}, {'schema': True}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'full-check'):
                parse_event(descriptor, _ResponseBody(response, {**receipt, **changes}))

    def test_wrong_event_redirect_duplicate_keys_and_excess_variants_fail(self):
        descriptor, _, _, response, _ = recipe()
        wrong = json.loads(response)
        wrong['eventoURL'] = 'OTHER_EVENT'
        too_many = json.loads(response)
        too_many['arquivosEdital'] *= 9
        for raw in (json.dumps(wrong).encode(), b'{"eventoURL":"CGU_26_AFFC","eventoURL":"other"}', json.dumps(too_many).encode()):
            with self.assertRaises(ValueError):
                parse_event(descriptor, changed(response, raw))
        redirected = _ResponseBody(response, {**response.http_evidence, 'final_url': 'https://other.example.org/event'})
        with self.assertRaisesRegex(ValueError, 'exact successful'):
            parse_event(descriptor, redirected)


class AuxiliaryParentTest(unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository
    prepare = AcquisitionAssertions.prepare
    record = AcquisitionAssertions.record
    candidate = AcquisitionAssertions.candidate
    run_inspection_fetch = AcquisitionAssertions.run_inspection_fetch
    inspected = AcquisitionAssertions.inspected
    scan = AcquisitionAssertions.scan
    retain = AcquisitionAssertions.retain
    job = AcquisitionAssertions.job
    institution_link = AcquisitionAssertions.institution_link
    acquire = AcquisitionAssertions.acquire

    def test_actual_institution_edge_qualifies_only_current_exact_organizer_parent(self):
        self.institution_link()
        entry, outcome, _ = self.acquire()
        self.assertEqual(outcome, 'organizer_reader_ready')
        descriptor, _, _, _, _ = recipe()
        descriptor.update(canonical_page_url=entry['url'], endpoint_url='https://api.example.org/events/one',
                          route_key='one', event_key='one', event_key_comparison='exact')
        descriptor['script']['endpoint_literal'] = 'https://api.example.org/events'
        proof = entry['authority_evidence']
        descriptor['parent'] = {'registry_id': entry['id'], 'authority_fingerprint': _authority_fingerprint(entry),
            'organizer_link_id': proof['organizer_link_id'], 'organizer_link_fingerprint': proof['organizer_link_fingerprint']}
        with self.repo.connection() as db:
            current = require_auxiliary_parent(db, descriptor)
        self.assertFalse(current['authority_granted_to_api'])
        self.assertEqual(current['transport_scope']['roots'], [])
        registry = SourceRegistry(self.repo)
        changed_entry = registry.get(entry['id'])
        changed_entry['authority_status'] = 'rejected'
        registry.revise(changed_entry, changed_entry['revision'], 'isolated parent revocation')
        with self.repo.connection() as db, self.assertRaises(RouteChanged):
            require_auxiliary_parent(db, descriptor)


if __name__ == '__main__':
    unittest.main()
