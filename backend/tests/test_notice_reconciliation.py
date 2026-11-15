from postgres_fixtures import PostgreSQLFixture as LocalRepository
from research_fixtures import configured_observation
import hashlib
import json
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from app.assessment import assess_observation, automatic_opportunity
from app.notice_identity import complete_notice_text_hash
from app.notice_reconciliation import reconcile_exact_notices, undo_exact_notice_alias


def opening_document(url='https://prefeitura.pbh.gov.br/original.pdf'):
    return {'url': url, 'kind': 'edital', 'status': 'extracted', 'media_type': 'application/pdf',
            'sha256': hashlib.sha256(url.encode()).hexdigest(), 'pages': [
                {'page': 1, 'text': 'EDITAL Nº 01/2026 DE ABERTURA DO CONCURSO PÚBLICO\n'
                 'Cargo: Analista de Tecnologia da Informação. Regime celetista.'},
                {'page': 2, 'text': 'Inscrições até 17/11/2099. Prova objetiva com 40 questões.'}]}


class CompleteNoticeIdentityTest(unittest.TestCase):
    def test_only_whitespace_changes_have_the_same_full_text_hash(self):
        first = opening_document()
        second = opening_document('https://prefeitura.pbh.gov.br/signed.pdf')
        for page in second['pages']:
            page['text'] = '\n  '.join(page['text'].split())
        self.assertEqual(complete_notice_text_hash(first), complete_notice_text_hash(second))
        second['pages'][1]['text'] = second['pages'][1]['text'].replace('questões', 'itens')
        self.assertNotEqual(complete_notice_text_hash(first), complete_notice_text_hash(second))

    def test_incomplete_and_nonopening_documents_have_no_identity(self):
        first = opening_document()
        invalid = [dict(first, status='extracted_partial'), dict(first, status='needs_ocr'),
                   dict(first, kind='gazette_act'), dict(first, media_type='text/html', url='https://example.org'),
                   dict(first, truncated=True), dict(first, partial=True), dict(first, pages=[]),
                   dict(first, pages=[{'page': 1000, 'text': 'truncated'}]),
                   dict(first, pages=[{'page': number, 'text': 'page'} for number in range(1, 1001)]),
                   dict(first, pages=[{'page': 1, 'text': 'EDITAL DE CONVOCAÇÃO PARA PROVAS'}]),
                   dict(first, pages=[{'page': 1, 'text': ' '}]),
                   dict(first, pages=[{'page': '1', 'text': 'invalid page'}]),
                   dict(first, pages=[{**first['pages'][0], 'page': 2}]),
                   dict(first, pages=[first['pages'][0], {**first['pages'][1], 'page': 3}])]
        for document in invalid:
            with self.subTest(status=document['status'], kind=document['kind'], pages=len(document['pages'])):
                self.assertIsNone(complete_notice_text_hash(document))
        with self.assertRaises(ValueError):
            complete_notice_text_hash(None)


class NoticeReconciliationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = LocalRepository(str(Path(self.tmp.name) / 'catalog.sqlite3'))

    def seed(self, identifier, document=None, institution='Prefeitura de Belo Horizonte', verification='automatic_evidence'):
        document = opening_document('https://prefeitura.pbh.gov.br/' + identifier + '.pdf') if document is None else document
        observation = configured_observation({'url': 'https://prefeitura.pbh.gov.br/concurso/' + identifier,
                       'title': 'Concurso público TI', 'institution': institution, 'documents': [document]})
        observation['assessment'] = assess_observation('bh', observation)
        with self.repo.connection() as db:
            run_id = db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,?,?,?)',
                                ('bh', 'partial', '2026-10-31T12:00:00Z', '{}')).lastrowid
            observation_id = db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?) RETURNING id',
                                       (run_id, json.dumps(observation))).fetchone()[0]
            item = automatic_opportunity('bh', {**observation, 'id': observation_id})
            payload = json.dumps(asdict(replace(item, id=identifier, verification=verification)))
            db.execute('INSERT INTO opportunities(id,payload,category) VALUES (?,?,?)', (identifier, payload, 'confirmed'))
            db.execute('INSERT INTO opportunity_versions(opportunity_id,payload,category,recorded_at) VALUES (?,?,?,?)',
                       (identifier, payload, 'confirmed', '2026-10-31T12:00:00Z'))
            proof = self.repo._notice_proof('bh', observation)
            self.repo._link_opportunity_evidence(db, identifier, observation_id, 'primary', proof)
        return observation_id

    def test_exact_text_mirrors_keep_earliest_id_origins_owners_and_history_then_undo(self):
        first_id = self.seed('z-earliest')
        second_document = opening_document('https://prefeitura.pbh.gov.br/a-signed.pdf')
        for page in second_document['pages']:
            page['text'] = '\n '.join(page['text'].split())
        second_id = self.seed('a-later', second_document)
        alice = self.repo.create_user('alice', 'first')
        bob = self.repo.create_user('bob', 'second')
        self.repo.save(alice, 'z-earliest')
        self.repo.save(bob, 'a-later')
        with self.repo.connection() as db:
            saved_rows = [tuple(row) for row in db.execute('SELECT user_id,opportunity_id FROM saved ORDER BY user_id')]
        history = {key: self.repo.opportunity_history(key) for key in ('z-earliest', 'a-later')}
        originals = {key: self.repo.opportunity(key) for key in history}
        report = reconcile_exact_notices(self.repo)
        self.assertEqual([(entry['alias_id'], entry['canonical_id']) for entry in report['aliased']],
                         [('a-later', 'z-earliest')])
        self.assertEqual(self.repo.saved(alice), ['z-earliest'])
        self.assertEqual(self.repo.saved(bob), ['z-earliest'])
        with self.repo.connection() as db:
            self.assertEqual([tuple(row) for row in db.execute('SELECT user_id,opportunity_id FROM saved ORDER BY user_id')], saved_rows)
        self.assertEqual(self.repo.opportunity('a-later')['category'], 'alias')
        self.assertEqual(self.repo.canonical_opportunity_id('a-later'), 'z-earliest')
        self.assertEqual({row['id'] for row in self.repo.opportunity_observations('z-earliest')}, {first_id, second_id})
        self.assertEqual(reconcile_exact_notices(self.repo)['aliased'], [])
        undone = undo_exact_notice_alias(self.repo, 'a-later')
        self.assertTrue(undone['restored'])
        self.assertEqual(self.repo.saved(bob), ['a-later'])
        for key in history:
            self.assertEqual(self.repo.opportunity_history(key), history[key])
            self.assertEqual(self.repo.opportunity(key), originals[key])
        self.assertFalse(undo_exact_notice_alias(self.repo, 'a-later')['restored'])

    def test_any_changed_non_whitespace_word_prevents_consolidation(self):
        self.seed('first')
        changed = opening_document('https://prefeitura.pbh.gov.br/changed.pdf')
        changed['pages'][1]['text'] = changed['pages'][1]['text'].replace('questões', 'itens')
        self.seed('changed', changed)
        self.assertEqual(reconcile_exact_notices(self.repo)['aliased'], [])
        self.assertEqual(len(self.repo.catalog()), 2)

    def test_fresh_incoming_evidence_keeps_one_card_after_reconciliation(self):
        self.seed('z-earliest')
        self.seed('a-later')
        reconcile_exact_notices(self.repo)
        self.repo.record_source_run('bh', {'source': 'bh', 'status': 'partial',
            'checked_at': '2026-10-31T12:01:00Z', 'observations': [configured_observation({
                'url': 'https://prefeitura.pbh.gov.br/concurso/new-discovery',
                'title': 'Concurso público TI', 'institution': 'Prefeitura de Belo Horizonte',
                'documents': [opening_document('https://prefeitura.pbh.gov.br/new-mirror.pdf')]})]})
        self.assertEqual([item['id'] for item in self.repo.catalog()], ['z-earliest'])
        self.assertEqual(self.repo.canonical_opportunity_id('a-later'), 'z-earliest')
        self.assertEqual(self.repo.opportunity('a-later')['category'], 'alias')

    def test_existing_identical_official_url_gate_remains_available(self):
        document = opening_document()
        self.seed('first', document)
        self.seed('mirror', opening_document())
        report = reconcile_exact_notices(self.repo)
        self.assertEqual([(entry['alias_id'], entry['canonical_id']) for entry in report['aliased']],
                         [('mirror', 'first')])

    def test_exact_body_requires_the_same_explicit_issuer_and_notice_id(self):
        self.seed('first')
        self.seed('other-institution', institution='Outro órgão público')
        changed = opening_document('https://prefeitura.pbh.gov.br/other-edital.pdf')
        changed['pages'][0]['text'] = changed['pages'][0]['text'].replace('01/2026', '02/2026')
        self.seed('other-edital', changed)
        self.assertEqual(reconcile_exact_notices(self.repo)['aliased'], [])

    def test_human_reviewed_duplicates_are_reported_without_changing_either_record(self):
        self.seed('first')
        self.seed('reviewed', verification='reviewed')
        before = self.repo.review_targets()
        report = reconcile_exact_notices(self.repo)
        self.assertEqual(report['aliased'], [])
        self.assertEqual(report['human_review_conflicts'][0]['opportunity_ids'], ['first', 'reviewed'])
        self.assertEqual(self.repo.review_targets(), before)


if __name__ == '__main__':
    unittest.main()
