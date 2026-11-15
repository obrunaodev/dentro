from postgres_fixtures import PostgreSQLFixture as LocalRepository
import hashlib
import json
import tempfile
import os
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path

from app.assessment import assess_observation, automatic_id
from app.domain import Opportunity
from app.job_queue import JobQueue
from app.publication_context import recover_publication_context
from app.publication_jobs import dispatch_publication_reassessment, reassess_publication
from app.worker import process_job
from platform_fixtures import seed_registry


class NoticeEvidenceTest(unittest.TestCase):
    def observation(self):
        issuer = 'Tribunal Regional Federal da Região Exemplo'
        root = 'https://publisher.example.org/contest'
        def document(name, text, kind):
            return {'url': root + '/' + name, 'kind': kind, 'status': 'extracted',
                    'media_type': 'application/pdf', 'sha256': hashlib.sha256(text.encode()).hexdigest(),
                    'pages': [{'page': 1, 'text': text}]}
        primary = document('opening.pdf', issuer + ', torna público o concurso. '
            'EDITAL 01/2026 DE ABERTURA DO CONCURSO PÚBLICO. Regime estatutário. '
            'Quadro permanente de pessoal com jurisdição no Estado de Minas Gerais.', 'edital')
        annex = document('roles.pdf', issuer + ', publica o ANEXO I AO EDITAL 01/2026. '
            'Cargo: Analista de Tecnologia da Informação. Vagas: 2.', 'annex')
        return {'url': root, 'title': 'Concurso', 'institution': issuer,
                'source_definition': {'jurisdiction': 'federal', 'role': 'institution'},
                'documents': [primary, annex]}

    def test_matching_official_annex_supplies_roles_with_its_own_citation(self):
        observation = self.observation()
        result = assess_observation('source', observation)
        self.assertTrue(result['auto_publish'], result['missing'])
        self.assertEqual(result['fields']['workplace'], 'MG')
        self.assertEqual(result['source_url'], observation['documents'][0]['url'])
        self.assertTrue(all(proof['source_url'].endswith('/roles.pdf') for proof in result['evidence']['role_status']))
        self.assertEqual(result['details']['supporting_documents'][0]['url'], observation['documents'][1]['url'])

    def test_same_number_from_another_issuer_or_another_edital_cannot_supply_roles(self):
        for old, new in (('Região Exemplo', 'Outra Região'), ('01/2026', '02/2026')):
            with self.subTest(replacement=new):
                observation = self.observation()
                annex = observation['documents'][1]
                annex['pages'][0]['text'] = annex['pages'][0]['text'].replace(old, new)
                self.assertFalse(assess_observation('source', observation)['auto_publish'])

    def test_unofficial_or_unextracted_annex_cannot_complete_publication(self):
        for changes in ({'url': 'https://unrelated.example/roles.pdf'}, {'status': 'extracted_partial'},
                        {'relationship': 'similar'}, {'relationship': 'unassociated'}):
            with self.subTest(changes=changes):
                observation = self.observation()
                observation['documents'][1].update(changes)
                self.assertFalse(assess_observation('source', observation)['auto_publish'])

    def test_conflicting_regimes_are_explicit_and_prevent_publication(self):
        observation = self.observation()
        observation['documents'][1]['pages'][0]['text'] += ' Regime celetista.'
        result = assess_observation('source', observation)
        self.assertFalse(result['auto_publish'])
        self.assertIn('regime_conflict', result['missing'])

    def test_linked_publication_keeps_its_own_authority_and_page_citations(self):
        observation = self.observation()
        annex = observation['documents'].pop()
        annex['url'] = 'https://organizer.example/contest/roles.pdf'
        observation['related_publications'] = [{'url': 'https://organizer.example/contest',
                                               'title': 'Anexo oficial', 'documents': [annex]}]
        result = assess_observation('source', observation)
        self.assertTrue(result['auto_publish'], result['missing'])
        self.assertEqual(result['evidence']['role_status'][0]['source_url'], annex['url'])
        self.assertEqual(result['evidence']['role_status'][0]['page'], 1)


class PublicationRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.repo = LocalRepository(str(Path(self.directory.name) / 'catalog.sqlite'))

    def test_registry_recovers_only_exact_publisher_paths_and_keeps_original_context(self):
        entry = seed_registry(self.repo, self.directory.name)
        original = {'url': entry['url'] + '/edition', 'title': 'Diário', 'documents': []}
        unchanged = deepcopy(original)
        result = recover_publication_context(self.repo, original)
        self.assertEqual(result['source_definition']['branch'], entry['branch'])
        self.assertEqual(result['context_recovery']['registry_id'], entry['id'])
        self.assertEqual(original, unchanged)
        for url in ('https://publisher.example.org.evil.example/journal/edition',
                    'https://publisher.example.org/journal-unrelated/edition'):
            self.assertEqual(recover_publication_context(self.repo, {**original, 'url': url})[
                'context_recovery']['status'], 'unresolved')

    def test_rejected_or_ambiguous_registry_entries_cannot_supply_context(self):
        entry = seed_registry(self.repo, self.directory.name)
        observation = {'url': entry['url'] + '/edition', 'title': 'Diário'}
        with self.repo.connection() as db:
            db.execute("UPDATE registry_sources SET authority_status='rejected'")
        self.assertEqual(recover_publication_context(self.repo, observation)['context_recovery']['status'], 'unresolved')
        other = deepcopy(entry)
        other.update(id='other', branch='judiciary')
        other['definition']['branch'] = 'judiciary'
        with self.repo.connection() as db:
            db.execute("UPDATE registry_sources SET authority_status='seeded'")
            db.execute('''INSERT INTO registry_sources(id,jurisdiction,branch,state,municipality_id,url,payload,updated_at)
                VALUES (?,?,?,?,?,?,?,?)''', ('other', other['jurisdiction'], other['branch'],
                other['geography']['state'], None, other['url'], json.dumps(other), '2026-11-01'))
        self.assertEqual(recover_publication_context(self.repo, observation)['context_recovery']['status'], 'unresolved')

    def test_malformed_queue_payloads_fail_before_accessing_archives(self):
        for value in (None, '1', True, 0):
            with self.subTest(value=value), self.assertRaises(ValueError):
                reassess_publication(self.repo, {'payload': {'observation_id': value}})

    def test_obsolete_policy_job_does_not_reassess_archived_evidence(self):
        self.assertIsNone(reassess_publication(self.repo,
            {'job_key': 'publication:10:1', 'payload': {'observation_id': 1}}))

    def test_publication_consumer_entrypoint_accepts_its_separate_queue_kind(self):
        environment = {**os.environ, 'DENTRO_DATA_DIR': self.directory.name, 'DATABASE_URL': self.repo.database_url}
        result = subprocess.run([sys.executable, '-m', 'app.worker', '--kind', 'publication', '--once'],
                                env=environment, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_queued_repair_restores_legacy_trt_record_without_manual_publication(self):
        observation = json.loads((Path(__file__).parent / 'fixtures/trt3_2022_opening.json').read_text())
        observation['assessment'] = {'version': 6}
        with self.repo.connection() as db:
            run = db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,?,?,?)',
                             ('legacy', 'partial', '2026-10-31T12:00:00Z', '{}')).lastrowid
            db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?)', (run, json.dumps(observation)))
            identifier = db.execute('SELECT rowid AS id FROM source_observations').fetchone()['id']
        item = Opportunity(automatic_id('legacy', observation), 'Concurso', observation['institution'],
                           'federal', 'closed', 'confirmed_it', 'MG', 'statutory', 'concurso',
                           observation['documents'][0]['url'], observation_id=identifier,
                           verification='automatic_evidence', requires_review=True)
        self.repo.put_reviewed_opportunity(item)
        checkpoint = self.repo.source_checkpoint('legacy')
        queue = JobQueue(self.repo)
        self.assertEqual(len(dispatch_publication_reassessment(self.repo, queue)), 1)
        self.assertEqual(dispatch_publication_reassessment(self.repo, queue), [])
        job = queue.claim(['publication_reassessment'])
        snapshot = str(Path(self.directory.name) / 'catalog.json')
        self.assertEqual(process_job(self.repo, queue, job, snapshot), 'succeeded')
        current = self.repo.opportunity(item.id)
        self.assertEqual(current['category'], 'confirmed')
        self.assertFalse(current['requires_review'])
        self.assertEqual(current['workplace'], 'MG')
        self.assertEqual(len(json.loads(Path(snapshot).read_text())['items']), 1)
        self.assertEqual(self.repo.source_checkpoint('legacy'), checkpoint)
        self.assertEqual(self.repo.observation(identifier)['assessment']['version'], 6)
        self.assertEqual(dispatch_publication_reassessment(self.repo, queue), [])

    def test_missing_publisher_context_preserves_verified_record_with_observable_reason(self):
        observation = NoticeEvidenceTest().observation()
        self.repo.record_source_run('source', {'status': 'partial', 'checked_at': '2026-11-01T01:00:00Z',
                                             'observations': [observation]})
        original = self.repo.catalog()[0]
        changed = deepcopy(observation)
        changed.pop('source_definition')
        for document in changed['documents']:
            document['pages'][0]['text'] = document['pages'][0]['text'].replace('Tribunal Regional Federal', 'Órgão')
            document['sha256'] = 'replacement'
        self.repo.record_source_run('source', {'status': 'partial', 'checked_at': '2026-11-01T02:00:00Z',
                                             'observations': [changed]})
        self.assertEqual(self.repo.catalog()[0]['id'], original['id'])
        decisions = self.repo.source_runs()[0]['publication_decisions']
        self.assertEqual(decisions[0]['outcome'], 'preserved')
        self.assertIn('Publisher context', decisions[0]['reason'])
