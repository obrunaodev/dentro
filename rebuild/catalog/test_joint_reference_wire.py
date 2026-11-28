"""Verify the joint historical reference contract and public projection."""

from copy import deepcopy
from datetime import datetime, timezone
import unittest
from uuid import uuid4

from rebuild.catalog.reference_preview import _present
from rebuild.catalog import joint_reference_wire, official_catalog_wire, official_wire, wire
from rebuild.catalog.joint_reference_delivery import _reference_payload


def proof():
    """Build a fixture with a separate publisher and a single role."""
    return {'identifier': '3/2025', 'jurisdiction': 'municipal:3106200', 'signed_on': '2025-01-07',
            'issuers': [{'name': 'Secretaria A', 'acronym': 'AAA'}, {'name': 'Hospital X', 'acronym': 'XYZ'}],
            'publisher': 'Outra Secretaria', 'publisher_acronym': 'OUT', 'role_in_opening': 'Médico',
            'gazette_url': 'https://dom-web.pbh.gov.br/visualizacao/ato/1234',
            'pdf_url': 'https://prefeitura.pbh.gov.br/edital.pdf', 'pdf_digest': 'a' * 64,
            'gazette_body_digest': 'b' * 64, 'published_on': '2025-01-08',
            'it_status': 'ineligible', 'source_checked_at': '2026-11-18T22:04:08.317384Z'}


class JointReferenceWireTests(unittest.TestCase):
    def test_historical_views_preserve_issuers_and_role_status(self):
        for it_status in ('eligible', 'ineligible', 'unresolved'):
            with self.subTest(it_status=it_status):
                payload = _reference_payload({**proof(), 'it_status': it_status})
                version = joint_reference_wire.VERSION
                checksum = wire.digest(payload)
                envelope = {'schema_version': version, 'message_id': str(uuid4()), 'kind': 'catalog_revision',
                            'subject': 'iaia-transfer', 'audience': 'vps-transfer', 'stream': 'iaia-events',
                            'sequence': 1, 'payload_digest': checksum, 'payload': payload}
                self.assertEqual(official_wire.reference_version(payload), version)
                self.assertEqual(official_catalog_wire.validate_envelope(envelope), envelope)
                with self.assertRaises(wire.ContractError):
                    official_wire.validate_reference_payload(payload, official_wire.MULTIPAGE_VERSION)
                scope = payload['effective_scope']
                row = (True, payload['contest_id'], scope['act_id'], scope['offering_id'], 1,
                       datetime.now(timezone.utc), checksum, payload, version)
                public = _present(row)
                self.assertEqual(public['opening']['issuers'], payload['opening']['issuers'])
                self.assertEqual(public['source']['publisher']['acronym'], 'OUT')
                self.assertEqual((public['it_status'], public['current_status']), (it_status, 'unverified'))
                self.assertIs(public['selection_eligible'], False)

    def test_wire_rejects_duplicate_issuers_and_fabricated_current_status(self):
        payload = _reference_payload(proof())
        for section, field, value in (
                ('opening', 'issuers', [payload['opening']['issuers'][0]] * 2),
                ('source', 'original_url', 'https://localhost/edital.pdf'),
                ('view', 'lifecycle', 'edital_published'),
                ('view', 'selection_eligible', 0), ('view', 'it_status', 'unknown')):
            with self.subTest(field=field), self.assertRaises(wire.ContractError):
                invalid = deepcopy(payload)
                invalid[section][field] = value
                joint_reference_wire.validate_payload(invalid)
