"""Exercise signed, append-only interpretation of a municipal homologation."""
from copy import deepcopy
import os
import unittest
from uuid import uuid4

import psycopg

from rebuild.catalog import lifecycle_wire, wire
from rebuild.catalog.act_delivery import publish_act
from rebuild.catalog.delivery_outbox import _entry
from rebuild.catalog.lifecycle_correction_sender import correction_witness
from rebuild.catalog.lifecycle_receiver import _extends_history
from rebuild.events.test_act_snapshots import evidence


def publications():
    opening = evidence(uuid4().hex, stage='edital_published')
    opening['identity']['kind'] = 'edital'
    party = dict(institution_id=opening['identity']['issuer_id'], name='Câmara Municipal de Exemplo',
                 level='municipal', power='legislative', jurisdiction_uf='42', jurisdiction_city='4200000')
    opening['beneficiary'] = party
    neutral = evidence(uuid4().hex, signed='2026-08-01', stage=None, refs=[opening])
    neutral['beneficiary'] = party
    neutral['identity']['kind'] = 'publicacao'
    for index, act in enumerate((opening, neutral), 1):
        act['source']['url'] = f'https://diariomunicipal.sc.gov.br/atos/{index}'
    fact = dict(basis='operative_declaration', opening_document=opening['source']['document_digest'],
                act_document=neutral['source']['document_digest'], proof_digest='d' * 64)
    final = dict(neutral, facts={'whole_homologation': fact})
    return opening, neutral, final


class MunicipalHomologationWireTests(unittest.TestCase):
    def test_final_is_an_append_only_finding_on_the_same_neutral_publication(self):
        opening, neutral, final = publications()
        initial = dict(contest_id=str(uuid4()), revision=2, beneficiary=opening['beneficiary'],
                       acts=[opening, neutral], lifecycle='edital_published', it_status='unresolved', workplace_ufs=None)
        original = lifecycle_wire.public_snapshot(initial)
        corrected = lifecycle_wire.public_snapshot(dict(initial, revision=3, acts=[opening, final], lifecycle='finalized'))
        self.assertTrue(_extends_history(original['acts'], corrected['acts'], wire.digest(original), None))
        self.assertIsNone(corrected['acts'][1]['lifecycle'])
        self.assertFalse(_extends_history(corrected['acts'], original['acts'], wire.digest(corrected), None))
        for field, value in (('source', dict(final['source'], proof_id='1'*63+'0')),
                             ('published_on', '2026-08-02'), ('references', [])):
            changed = dict(final, **{field:value})
            self.assertFalse(_extends_history(original['acts'], [opening, changed], wire.digest(original), None))
        altered = deepcopy(final)
        altered['facts']['whole_homologation']['proof_digest'] = 'a'*64
        self.assertFalse(_extends_history(corrected['acts'], [opening, altered], wire.digest(corrected), None))

    def test_unsigned_scope_unmatched_original_duplicate_and_reordered_history_are_rejected(self):
        opening, neutral, final = publications()
        payload = dict(contest_id=str(uuid4()), revision=2, beneficiary=opening['beneficiary'], lifecycle='finalized',
                       acts=[opening, final], it_status='unresolved', workplace_ufs=None)
        proof = final['facts']['whole_homologation']
        for bad in ({'basis':'partial'}, {'opening_document':'a'*64}, {'act_document':'b'*64}, {'proof_digest':'x'}):
            changed = dict(final, facts={'whole_homologation':proof | bad})
            with self.subTest(bad=bad), self.assertRaises(wire.ContractError):
                lifecycle_wire.validate_payload(dict(payload, acts=[opening, changed]))
        duplicate = dict(neutral, identity=dict(neutral['identity'], identifier='another identifier'))
        for acts in ([final], [final, opening], [opening, duplicate, final],
                     [dict(opening, lifecycle='registration_open'), final],
                     [opening, dict(final, references=[dict(opening['identity'], identifier='other')])]):
            with self.subTest(acts=acts), self.assertRaises(wire.ContractError):
                lifecycle_wire.validate_payload(dict(payload, acts=acts))


@unittest.skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'Isolated migrated database required')
class MunicipalHomologationDeliveryTests(unittest.TestCase):
    def test_replay_preserves_the_signed_opening_and_neutral_history_without_duplicating_the_act(self):
        with psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN']) as db, db.transaction(force_rollback=True):
            opening, neutral, final = publications()
            first = publish_act(db, opening)
            second = publish_act(db, neutral)
            original = _entry(db, second['sequence']).message
            third = publish_act(db, final)
            corrected = _entry(db, third['sequence']).message
            self.assertEqual((third['revision'], third['contest_id']), (3, first['contest_id']))
            self.assertEqual(_entry(db, second['sequence']).message, original)
            self.assertEqual((original['payload']['lifecycle'], original['payload']['acts']),
                             ('edital_published', [opening, neutral]))
            self.assertEqual((corrected['payload']['lifecycle'], corrected['payload']['acts']), ('finalized', [opening, final]))
            self.assertIsNone(correction_witness(db, corrected))
            for old in (opening, neutral, final):
                self.assertEqual(publish_act(db, old), dict(third, status='replayed'))
            changed = deepcopy(final)
            changed['facts']['whole_homologation']['proof_digest'] = 'f'*64
            self.assertEqual(publish_act(db, changed)['status'], 'pending')

    def test_a_new_verified_final_and_a_later_neutral_call_share_one_closed_contest(self):
        with psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN']) as db, db.transaction(force_rollback=True):
            opening, _, final = publications()
            first = publish_act(db, opening)
            mismatched = deepcopy(final)
            mismatched['facts']['whole_homologation']['opening_document'] = 'e'*64
            self.assertEqual(publish_act(db, mismatched)['reason'], 'conflicting_homologation_opening')
            self.assertEqual(publish_act(db, final)['revision'], 2)
            call = dict(final, facts={}, published_on='2026-09-02',
                        identity=dict(final['identity'], identifier='chamamento', signed_on='2026-09-01'),
                        source=dict(final['source'], url='https://diariomunicipal.sc.gov.br/atos/3', document_digest='c'*64))
            third = publish_act(db, call)
            result = _entry(db, third['sequence']).message['payload']
            self.assertEqual((result['contest_id'], result['revision'], result['lifecycle'], len(result['acts'])),
                             (first['contest_id'], 3, 'finalized', 3))
