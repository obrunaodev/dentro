"""Exercise exact act identity and append-only snapshots on an isolated database."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import os
from threading import Barrier
import unittest

import psycopg

from rebuild.events.act_snapshots import record_act
from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.institutions.source import digest

DSN = os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN')
ISSUER, BENEFICIARY = ('institution:' + letter * 64 for letter in 'ab')


def evidence(number, *, signed='2026-07-01', stage='authorized', refs=(), facts=None, issuer=ISSUER):
    return {
        'identity': {'issuer_id': issuer, 'kind': 'portaria', 'identifier': str(number), 'signed_on': signed},
        'references': [ref['identity'] for ref in refs],
        'beneficiary': {'institution_id': BENEFICIARY, 'name': 'Autarquia Federal',
                        'level': 'federal', 'power': 'executive', 'jurisdiction_uf': None, 'jurisdiction_city': None},
        'lifecycle': stage, 'published_on': signed,
        'source': {'url': f'https://in.gov.br/atos/{number}', 'document_digest': digest(str(number).encode()),
                   'proof_id': '1' * 64},
        'facts': facts if facts is not None else {},
    }


class EvidenceTests(unittest.TestCase):
    def test_identity_includes_issuing_authority_date_and_printed_number(self):
        rows = [evidence(1), evidence(1, issuer=BENEFICIARY), evidence(1, signed='2025-07-01'), evidence(2)]
        self.assertEqual(len({validate_evidence(row)[0] for row in rows}), 4)

    def test_rejects_bad_date_source_self_reference_and_unverified_territory_code(self):
        self_reference = evidence(1, refs=[evidence(1)])
        bad_date = {**evidence(1), 'published_on': '2026-05-01'}
        bad_url = evidence(1)
        bad_url['source']['url'] = 'https://127.0.0.1/test.pdf'
        bad_ufs = evidence(1, facts={'workplace_ufs': ['99']})
        for item in (self_reference, bad_date, bad_url, bad_ufs):
            with self.subTest(item=item), self.assertRaises(ValueError):
                validate_evidence(item)


@unittest.skipUnless(DSN, 'Set DENTRO_TEST_OFFICIAL_ACT_DSN to a migrated isolated iaia database')
class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.connection = psycopg.connect(DSN, autocommit=True)
        self.addCleanup(self.connection.close)
        transaction = self.connection.transaction(force_rollback=True)
        transaction.__enter__()
        self.addCleanup(transaction.__exit__, None, None, None)

    def record(self, value, **kwargs):
        return record_act(self.connection, value, **kwargs)

    def test_first_act_visible_then_advances_with_explicit_reference(self):
        authorization = evidence(1)
        first = self.record(authorization)['snapshot']
        self.assertEqual((first['revision'], first['lifecycle'], first['it_status'], first['workplace_ufs']),
                         (1, 'authorized', 'unresolved', None))
        notice = evidence(2, signed='2026-08-01', stage='edital_published', refs=[authorization],
                          facts={'it_status': 'eligible', 'workplace_ufs': ['31']})
        second = self.record(notice)['snapshot']
        self.assertEqual((second['contest_id'], second['revision'], second['lifecycle']), (
            first['contest_id'], 2, 'edital_published'))
        self.assertEqual((second['it_status'], second['workplace_ufs'], second['acts']), (
            'eligible', ['31'], [authorization, notice]))
        source_recheck = deepcopy(authorization)
        source_recheck['source']['proof_id'] = '2' * 64
        self.assertEqual(self.record(source_recheck), {'status': 'replayed', 'snapshot': second})
        history = self.connection.execute('''SELECT snapshot FROM public.dentro_iaia_official_act_snapshot
            WHERE contest_id=%s ORDER BY revision''', (first['contest_id'],)).fetchall()
        self.assertEqual(history, [(first,), (second,)])

    def test_same_employer_has_separate_contests_and_conflicting_cites_stay_pending(self):
        a, b = evidence(1), evidence(2)
        first, second = (self.record(item)['snapshot'] for item in (a, b))
        self.assertNotEqual(first['contest_id'], second['contest_id'])
        self.assertEqual(self.record(evidence(3, refs=[a, b])),
                         {'status': 'pending', 'reason': 'conflicting_contest_references'})
        self.assertEqual(self.record(evidence(4, refs=[evidence(8)])),
                         {'status': 'pending', 'reason': 'unresolved_contest_reference'})
        self.assertEqual(self.record(evidence(5, stage=None)),
                         {'status': 'pending', 'reason': 'missing_contest_anchor'})
        self.assertEqual(self.record(a, contest_id=second['contest_id']),
                         {'status': 'pending', 'reason': 'conflicting_contest_references'})

    def test_amendment_and_earlier_act_do_not_rewind_current_stage(self):
        anchor = evidence(1, signed='2026-08-03', stage='edital_published')
        first = self.record(anchor)['snapshot']
        amendment = evidence(2, signed='2026-08-05', refs=[anchor], stage=None)
        amended = self.record(amendment)['snapshot']
        late = self.record(evidence(3, stage='preparatory'), contest_id=first['contest_id'])
        self.assertEqual((amended['lifecycle'], late['snapshot']['lifecycle'], late['snapshot']['revision']),
                         ('edital_published', 'edital_published', 3))

    def test_changed_exact_act_bytes_and_different_beneficiary_are_withheld(self):
        first = evidence(1)
        self.record(first)
        changed = deepcopy(first)
        changed['source']['document_digest'] = '2' * 64
        self.assertEqual(self.record(changed)['reason'], 'conflicting_act_evidence')
        wrong_employer = evidence(2, refs=[first])
        wrong_employer['beneficiary']['institution_id'] = ISSUER
        self.assertEqual(self.record(wrong_employer)['reason'], 'conflicting_contest_beneficiary')

    def test_republication_replaces_only_the_cited_original_in_either_order(self):
        for n, corrected_first in [(201,False),(202,True)]:
            original = evidence(n,facts={'official_section':'DO1','official_locator':{'page':'37'}})
            original['source']['url'] = f'https://www.in.gov.br/web/dou/-/original-{n}'
            correction = deepcopy(original)
            correction['source'].update(url=f'https://www.in.gov.br/web/dou/-/corrected-{n}',document_digest='9'*64)
            correction['facts'].update(official_section='DO1_EXTRA_A',official_locator={'page':'1'},
                corrects_dou_locator={'day':original['published_on'],'section':'DO1','page':'37'})
            first, second = (correction,original) if corrected_first else (original,correction)
            anchor = self.record(first)['snapshot']
            head = self.record(second)['snapshot']
            self.assertEqual((head['contest_id'],head['acts']), (anchor['contest_id'],[correction]))
            self.assertEqual(self.record(original)['status'],'replayed')
            adversary = deepcopy(original)
            adversary['source']['document_digest'] = '8'*64
            adversary['facts']['official_locator']['page'] = '99'
            self.assertEqual(self.record(adversary)['reason'],'conflicting_act_evidence')

    def test_routine_authorization_rechecks_preserve_verified_history(self):
        previous = {'role_title': 'Analista – Área: Tecnologia da Informação', 'exam_year': 2024,
                    'source_url': 'https://www.bcb.gov.br/content/opening.pdf',
                    'document_digest': '6' * 64, 'proof_id': '7' * 64}
        first = evidence(1, facts={'history_it': [previous]})
        initial = self.record(first)['snapshot']
        changed = evidence(1, facts={'official_locator': 'página 2'})
        revised = self.record(changed)['snapshot']
        self.assertEqual((revised['contest_id'], revised['revision'], revised['it_status']),
                         (initial['contest_id'], 2, 'unresolved'))
        self.assertEqual(revised['acts'][0]['facts']['history_it'], [previous])
        self.assertEqual(self.record(changed), {'status': 'replayed', 'snapshot': revised})
        with self.assertRaisesRegex(ValueError, 'subsequent authorized contest'):
            validate_evidence(evidence(2, stage='edital_published', facts={'history_it': [previous]}))
        with self.assertRaisesRegex(ValueError, 'subsequent authorized contest'):
            validate_evidence(evidence(3, facts={'history_it': [{**previous, 'exam_year': 2028}]}))

    def test_republication_requires_exact_preupgrade_original_when_section_is_unknown(self):
        original = evidence(203, facts={'official_locator': {'page':'17'}})
        original['source']['url'] = 'https://www.in.gov.br/web/dou/-/original-203'
        self.record(original)
        corrected = deepcopy(original)
        corrected['source'].update(url='https://www.in.gov.br/web/dou/-/corrected-203', document_digest='9'*64)
        corrected['facts'].update(official_section='DO1_EXTRA_A',official_locator={'page':'1'},
                                 corrects_dou_locator={'day':original['published_on'],'section':'DO1','page':'17'})
        self.assertEqual(self.record(corrected)['status'],'pending')
        corrected['facts']['corrects_document_digest'] = original['source']['document_digest']
        self.assertEqual(self.record(corrected)['snapshot']['revision'],2)

    def test_new_validated_facts_increment_revision_and_historical_replay_does_not_regress(self):
        first = evidence(1)
        self.record(first)
        new = {**first, 'facts': {'workplace_ufs': ['35']}}
        revised = self.record(new)['snapshot']
        self.assertEqual((revised['revision'], len(revised['acts']), revised['workplace_ufs']), (2, 1, ['35']))
        self.assertEqual(self.record(first), {'status': 'replayed', 'snapshot': revised})


@unittest.skipUnless(DSN, 'Set DENTRO_TEST_OFFICIAL_ACT_DSN to a migrated isolated iaia database')
class ConcurrentSnapshotTests(unittest.TestCase):
    def test_concurrent_first_observation_assigns_one_contest(self):
        ready = Barrier(2)
        observation = evidence(os.urandom(16).hex())
        def assign():
            with psycopg.connect(DSN) as connection:
                ready.wait(timeout=5)
                return record_act(connection, observation)
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = [executor.submit(assign) for _ in range(2)]
            first, replay = [result.result(timeout=10) for result in results]
        self.assertEqual({first['status'], replay['status']}, {'recorded', 'replayed'})
        self.assertEqual(first['snapshot'], replay['snapshot'])


if __name__ == '__main__':
    unittest.main()
