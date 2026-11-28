"""Exercise availability evidence shape and exact opening scope."""

from copy import deepcopy
import unittest

from rebuild.catalog.availability_wire import matches_opening, validate_evidence
from rebuild.catalog.test_lifecycle_wire import snapshot
from rebuild.delivery.contract import ContractError


def availability_observation(opening, *, day='2026-11-06', state='ongoing'):
    """Construct test-only portal evidence for a retained original."""
    source = {key: opening['source'][key] for key in ('url', 'document_digest')}
    source['official_gazette_url'] = opening['facts'].get('official_gazette_url')
    return {
        'identity': deepcopy(opening['identity']),
        'source_identity': source,
        'observed_on': day,
        'state': state,
        'reason': 'official_portal_active_membership' if state == 'ongoing' else 'official_portal_homologados_membership',
        'observation_source': {'url': 'https://prefeitura.pbh.gov.br/concursos', 'document_digest': 'a' * 64},
        'proof_id': 'b' * 64,
    }


def opening_snapshot(**kwargs):
    """Provide one independent official opening with confirmed IT and workplace."""
    payload = snapshot(**kwargs)
    act = payload['acts'][0]
    act['identity']['kind'] = 'edital'
    act['lifecycle'] = payload['lifecycle'] = 'edital_published'
    facts = {'it_status': 'eligible', 'workplace_ufs': ['31']}
    act['facts'] = facts.copy()
    payload.update(facts)
    return payload


class AvailabilityWireTests(unittest.TestCase):
    def test_opening_state_and_sources_are_bounded(self):
        opening = opening_snapshot()['acts'][0]
        value = availability_observation(opening)
        self.assertEqual(validate_evidence(value), value)
        self.assertTrue(matches_opening(opening, value))
        for changed in ({'state': 'finalized'}, {'observed_on': '2026-11-01'},
                        {'reason': 'official_portal_homologados_membership'},
                        {'identity': {**value['identity'], 'kind': 'portaria'}},
                        {'observation_source': {**value['observation_source'], 'url': 'javascript:alert(0)'}}):
            with self.subTest(changed=changed), self.assertRaises(ContractError):
                validate_evidence({**value, **changed})
        self.assertFalse(matches_opening(opening, {**value, 'source_identity': {
            **value['source_identity'], 'document_digest': 'c' * 64,
        }}))
