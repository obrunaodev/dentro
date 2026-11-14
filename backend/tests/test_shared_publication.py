from postgres_fixtures import PostgreSQLFixture as LocalRepository
import hashlib
import tempfile
import unittest
from pathlib import Path



class SharedPublicationTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = LocalRepository(str(Path(directory.name) / 'catalog.sqlite'))

    def record(self, source, role, state, text=None, checked='2026-11-01T12:00:00Z'):
        text = (text if text is not None else 'EDITAL 01/2026 DE ABERTURA DO CONCURSO PÚBLICO. '
                'Cargo: Analista de TI. Lotação: MG. Cargo: Técnico de TI. Lotação: DF. Regime celetista.')
        observation = {'url': 'https://official.example/contest', 'title': 'Concurso 01/2026',
            'institution': 'Órgão Nacional', 'source_definition': {'jurisdiction': 'federal', 'role': 'institution'},
            'research_context': {'states': [{'code': state, 'name': 'Estado Exemplo', 'cities': []}],
                                 'role_terms': [role], 'search_terms': ['concurso']},
            'documents': [{'url': 'https://official.example/opening.pdf', 'kind': 'edital', 'status': 'extracted',
                'media_type': 'application/pdf', 'sha256': hashlib.sha256(text.encode()).hexdigest(),
                'pages': [{'page': 1, 'text': text}]}]}
        self.repo.record_source_run(source, {'source': source, 'status': 'partial',
                                            'checked_at': checked, 'observations': [observation]})

    def test_another_users_unmatched_interest_does_not_retract_existing_official_facts(self):
        self.record('alice-query', 'Analista de TI', 'MG')
        identity = self.repo.catalog()[0]['id']
        self.record('bob-query', 'Engenheiro de Dados', 'DF')
        self.assertEqual([item['id'] for item in self.repo.catalog()], [identity])
        self.assertFalse(self.repo.catalog()[0]['requires_review'])

    def test_same_current_evidence_keeps_each_observed_role_and_workplace(self):
        self.record('alice-query', 'Analista de TI', 'MG')
        self.record('bob-query', 'Técnico de TI', 'DF')
        records = self.repo.public_records()
        self.assertEqual(len(records), 1)
        self.assertCountEqual([role['title'] for role in records[0]['details']['it_roles']],
                              ['Analista de TI', 'Técnico de TI'])
        self.assertCountEqual(records[0]['workplace'].split('/'), ['MG', 'DF'])
        self.assertNotIn('research_context', records[0])

    def test_changed_bytes_with_another_interest_do_not_retract_still_supported_roles(self):
        self.record('alice-query', 'Analista de TI', 'MG')
        original = self.repo.catalog()[0]
        self.record('bob-query', 'Engenheiro de Dados', 'DF', text=(
            'EDITAL 01/2026 DE ABERTURA DO CONCURSO PÚBLICO. '
            'Cargo: Analista de TI. Lotação: MG. Regime celetista. Nova edição corrigida.'),
            checked='2026-11-02T12:00:00Z')
        current = self.repo.catalog()[0]
        self.assertEqual(current['id'], original['id'])
        self.assertFalse(current['requires_review'])
        self.assertNotEqual(current['observation_id'], original['observation_id'])

    def test_changed_bytes_that_remove_the_governing_regime_require_review(self):
        self.record('alice-query', 'Analista de TI', 'MG')
        original = self.repo.catalog()[0]
        self.record('bob-query', 'Engenheiro de Dados', 'DF', text=(
            'EDITAL 01/2026 DE ABERTURA DO CONCURSO PÚBLICO. '
            'Cargo: Analista de TI. Lotação: MG. Regime não informado.'), checked='2026-11-02T12:00:00Z')
        self.assertEqual(self.repo.catalog(), [])
        self.assertTrue(self.repo.opportunity(original['id'])['requires_review'])

    def test_changed_current_notice_does_not_keep_roles_from_superseded_bytes(self):
        self.record('alice-query', 'Analista de TI', 'MG')
        self.record('bob-query', 'Técnico de TI', 'DF')
        self.record('bob-query', 'Técnico de TI', 'DF', text=(
            'EDITAL 01/2026 DE ABERTURA DO CONCURSO PÚBLICO. '
            'Cargo: Técnico de TI. Lotação: DF. Regime celetista.'), checked='2026-11-02T12:00:00Z')
        records = self.repo.public_records()
        self.assertEqual(len(records), 1)
        self.assertEqual([role['title'] for role in records[0]['details']['it_roles']], ['Técnico de TI'])
        self.assertEqual(records[0]['workplace'], 'DF')


if __name__ == '__main__':
    unittest.main()
