from postgres_fixtures import PostgreSQLFixture as LocalRepository
from research_fixtures import configured_observation
import tempfile
import unittest
import json
from dataclasses import asdict, replace
from pathlib import Path
from datetime import datetime, timezone

from app.domain import Opportunity


class RepositoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = LocalRepository(str(Path(self.tmp.name) / 'local.db'))
        self.alice = self.repo.create_user('alice', 'first')
        self.bob = self.repo.create_user('bob', 'second')
        self.item = Opportunity('1', 'Analista', 'Órgão', 'state', 'published',
                                'confirmed_it', 'MG', 'clt', 'concurso',
                                'https://example.org/edital')

    def _mgi_result(self, urls):
        workbook = 'https://www.gov.br/gestao/autorizacoes.xlsx'
        return {'source': 'mgi', 'status': 'partial', 'checked_at': '2026-10-31T12:00:00Z',
                'observations': [configured_observation({'title': f'Portaria {index}', 'institution': f'Órgão {index}',
                                  'url': url, 'workbook_url': workbook, 'sheet': 'Autorizações', 'row': str(index),
                                  'excerpt': 'Cargos: não informado. Tipo: Concurso Público.'}, 'federal', 'authorization')
                                 for index, url in enumerate(urls, 2)]}

    def _opening_result(self, source='bh', parent='https://prefeitura.pbh.gov.br/concurso', digest='same-opening'):
        text = ('EDITAL Nº 01/2026 — ABERTURA DO CONCURSO PÚBLICO. '
                'Cargo: Analista de Tecnologia da Informação. Regime celetista. Inscrições até 17/11/2099.')
        return {'source': source, 'status': 'partial', 'checked_at': '2026-10-31T12:00:00Z',
                'observations': [configured_observation({'title': 'Concurso público TI', 'institution': 'Prefeitura de Belo Horizonte',
                    'url': parent, 'documents': [{'url': 'https://prefeitura.pbh.gov.br/opening.pdf',
                        'sha256': digest, 'status': 'extracted', 'kind': 'edital', 'act_isolated': True,
                        'media_type': 'application/pdf', 'pages': [{'page': 1, 'text': text}]}]})]}

    def test_same_verified_opening_from_diary_and_portal_retains_one_id_and_all_evidence(self):
        self.repo.record_source_run('bh', self._opening_result())
        original = self.repo.catalog()[0]
        second = self._opening_result('bh_dom', 'https://dom-web.pbh.gov.br/edition#act-1')
        second['observations'][0]['diary_origin'] = {'source': 'bh_dom', 'act_url': second['observations'][0]['url']}
        self.repo.record_source_run('bh_dom', second)
        self.assertEqual(len(self.repo.catalog()), 1)
        self.assertEqual(self.repo.catalog()[0]['id'], original['id'])
        evidence = self.repo.opportunity_observations(original['id'])
        self.assertEqual({item['url'] for item in evidence}, {self._opening_result()['observations'][0]['url'], second['observations'][0]['url']})

    def test_stable_primary_cannot_be_replaced_by_a_different_or_unknown_edital(self):
        good = self._opening_result()
        self.repo.record_source_run('bh', good)
        original = self.repo.catalog()[0]
        for header in ('EDITAL Nº 001/2015 — ABERTURA DO CONCURSO PÚBLICO.', 'EDITAL DE ABERTURA DO CONCURSO PÚBLICO.'):
            bad = self._opening_result()
            bad['checked_at'] = '2026-10-31T12:02:00Z'
            document = bad['observations'][0]['documents'][0]
            document.update(url='https://prefeitura.pbh.gov.br/other.pdf', sha256='other-opening')
            document['pages'][0]['text'] = header + ' Cargo: Analista de Tecnologia da Informação. Regime celetista.'
            self.repo.record_source_run('bh', bad)
        current = self.repo.catalog()[0]
        self.assertEqual(current['source_url'], original['source_url'])
        self.assertEqual(current['details']['notice_id'], '01/2026')
        self.assertEqual(current['revision'], original['revision'])

    def test_exact_stable_identity_restores_older_good_primary_and_filters_only_bad_public_history(self):
        from app.assessment import automatic_opportunity
        good = self._opening_result()
        self.repo.record_source_run('bh', good)
        item_id = self.repo.catalog()[0]['id']
        bad = self._opening_result()
        bad['checked_at'] = '2026-10-31T12:02:00Z'
        document = bad['observations'][0]['documents'][0]
        document.update(url='https://prefeitura.pbh.gov.br/old-2015.pdf', sha256='old-2015')
        document['pages'][0]['text'] = document['pages'][0]['text'].replace('01/2026', '001/2015').replace('2099', '2018')
        run = self.repo.record_source_run('bh', bad)
        corrupted = automatic_opportunity('bh', self.repo.source_observations(run)[0])
        # Preserve the deployed pre-guard error as an audit fixture; the current writer correctly rejects it above.
        with self.repo.connection() as db:
            payload = json.dumps(asdict(corrupted), ensure_ascii=False)
            db.execute("UPDATE opportunities SET payload=?,category='confirmed' WHERE id=?", (payload, item_id))
            db.execute('INSERT INTO opportunity_versions(opportunity_id,payload,category,recorded_at) VALUES (?,?,?,?)',
                       (item_id, payload, 'confirmed', '2026-10-31T12:03:00Z'))
        self.repo.record_source_run('bh', good)
        self.assertEqual(self.repo.catalog()[0]['source_url'], good['observations'][0]['documents'][0]['url'])
        self.assertEqual(self.repo.catalog()[0]['details']['notice_id'], '01/2026')
        self.assertEqual(len(self.repo.opportunity_history(item_id)), 3)
        public = self.repo.public_records()[0]
        self.assertEqual(len(public['history']), 2)
        self.assertFalse(any(item['registration_deadline'] == '2018-11-17' for item in public['history']))
        self.assertEqual(public['registration_deadline'], '2099-11-17')

    def test_contradictory_legacy_proof_cannot_block_exact_primary_restoration(self):
        from app.assessment import automatic_opportunity
        good = self._opening_result()
        origin = {'act_isolated': True, 'notice_identifiers': [{'identifier': '01/2026'}]}
        good['observations'][0].update(diary_origin=origin, notice_identifiers=origin['notice_identifiers'])
        good_run = self.repo.record_source_run('bh', good)
        original = self.repo.catalog()[0]
        bad = self._opening_result()
        bad['checked_at'] = '2026-10-31T12:02:00Z'
        bad['observations'][0].update(diary_origin=origin, notice_identifiers=origin['notice_identifiers'])
        document = bad['observations'][0]['documents'][0]
        document.update(url='https://prefeitura.pbh.gov.br/old-2015.pdf', sha256='old-2015')
        document['pages'][0]['text'] = document['pages'][0]['text'].replace('01/2026', '001/2015').replace('2099', '2018')
        bad_run = self.repo.record_source_run('bh', bad)
        bad_observation = self.repo.source_observations(bad_run)[0]
        self.assertIn('contest_identity', bad_observation['assessment']['missing'])
        self.assertIsNone(self.repo._notice_proof('bh', bad_observation))
        corrupted = replace(Opportunity(**{key: value for key, value in original.items() if key not in ('category', 'revision')}),
            source_url=document['url'], observation_id=bad_observation['id'], requires_review=True,
            details=bad_observation['assessment']['details'])
        # The archived contradictory association existed before the guard and remains part of the audit ledger.
        with self.repo.connection() as db:
            db.execute("UPDATE opportunities SET payload=?,category='review' WHERE id=?", (json.dumps(asdict(corrupted)), original['id']))
            db.execute('''INSERT INTO opportunity_evidence(opportunity_id,observation_id,relationship,notice_id,notice_url,
                notice_sha256,institution,document_kind) VALUES (?,?,?,?,?,?,?,?)''', (original['id'], bad_observation['id'],
                'primary', '1/2015', document['url'], document['sha256'], original['institution'], 'edital'))
            stable = self.repo._stable_notice_proof(db, original['id'])
        self.assertEqual(stable['notice_id'], '1/2026')
        candidate = automatic_opportunity('bh', self.repo.source_observations(good_run)[0])
        self.assertTrue(self.repo.put_reviewed_opportunity(candidate, automatic=True))
        self.assertEqual(self.repo.catalog()[0]['source_url'], original['source_url'])
        self.assertFalse(self.repo.catalog()[0]['requires_review'])
        with self.repo.connection() as db:
            self.assertIsNotNone(db.execute('SELECT 1 FROM opportunity_evidence WHERE opportunity_id=? AND notice_id=?',
                                           (original['id'], '1/2015')).fetchone())

    def test_missing_optional_issuer_does_not_drop_a_verified_opening(self):
        result = self._opening_result()
        result['observations'][0]['institution'] = None
        self.repo.record_source_run('bh', result)
        self.assertEqual(len(self.repo.catalog()), 1)

    def test_exact_opening_association_preserves_manual_fields_and_revision(self):
        self.repo.record_source_run('bh', self._opening_result())
        item = self.repo.catalog()[0]
        reviewed = Opportunity(**{key: value for key, value in item.items() if key not in ('category', 'revision')})
        self.repo.put_reviewed_opportunity(replace(reviewed, title='Título revisado', verification='reviewed'), item['revision'])
        revision = self.repo.catalog()[0]['revision']
        self.repo.record_source_run('bh_dom', self._opening_result('bh_dom', 'https://dom-web.pbh.gov.br/edition#act-1'))
        self.assertEqual(len(self.repo.catalog()), 1)
        self.assertEqual(self.repo.catalog()[0]['title'], 'Título revisado')
        self.assertEqual(self.repo.catalog()[0]['revision'], revision)
        self.assertEqual(len(self.repo.opportunity_observations(item['id'])), 2)

    def test_changed_unreadable_notice_preserves_verified_card_and_records_reason(self):
        self.repo.record_source_run('bh', self._opening_result())
        item_id = self.repo.catalog()[0]['id']
        diary = self._opening_result('bh_dom', 'https://dom-web.pbh.gov.br/edition#act-1')
        self.repo.record_source_run('bh_dom', diary)
        diary['checked_at'] = '2026-10-31T12:01:00Z'
        diary['observations'][0]['documents'][0].update(sha256='changed-unreadable', status='extraction_failed', pages=[])
        self.repo.record_source_run('bh_dom', diary)
        self.assertEqual(self.repo.catalog()[0]['id'], item_id)
        self.assertFalse(self.repo.opportunity(item_id)['requires_review'])
        decisions = self.repo.source_runs()[0]['publication_decisions']
        self.assertEqual(decisions[0]['outcome'], 'preserved')
        self.assertIn('not been completely extracted', decisions[0]['reason'])

    def test_same_edition_hash_and_notice_number_do_not_merge_different_isolated_issuers(self):
        first = self._opening_result('bh_dom', 'https://dom-web.pbh.gov.br/edition#act-1')
        second = self._opening_result('bh_dom', 'https://dom-web.pbh.gov.br/edition#act-2')
        for index, result in enumerate((first, second), 1):
            item = result['observations'][0]
            item['institution'] = f'Órgão municipal {index}'
            document = item['documents'][0]
            document.update(url='https://dom-web.pbh.gov.br/journal.pdf', act_url=item['url'], kind='gazette_act',
                            act_sha256=f'isolated-act-{index}', sha256='whole-edition-sha')
            self.repo.record_source_run('bh_dom', result)
        self.assertEqual(len(self.repo.catalog()), 2)

    def test_republished_isolated_act_uses_body_hash_and_exact_issuer_instead_of_edition_hash(self):
        for index in (1, 2):
            result = self._opening_result('bh_dom', f'https://dom-web.pbh.gov.br/edition-{index}#act')
            item = result['observations'][0]
            item['documents'][0].update(url=f'https://dom-web.pbh.gov.br/journal-{index}.pdf', act_url=item['url'],
                kind='gazette_act', act_sha256='same-isolated-opening-body', sha256=f'different-edition-{index}')
            self.repo.record_source_run('bh_dom', result)
        self.assertEqual(len(self.repo.catalog()), 1)
        self.assertEqual(len(self.repo.opportunity_observations(self.repo.catalog()[0]['id'])), 2)

    def _seed_version_one_authorization(self, verification='automatic_evidence'):
        from app.assessment import automatic_id
        result = {'source': 'bh', 'status': 'partial', 'checked_at': '2026-10-31T12:00:00Z', 'observations': [
            configured_observation({'url': 'https://prefeitura.pbh.gov.br/concurso-02-2022', 'title': 'Edital 02/2022',
             'institution': 'Prefeitura de Belo Horizonte', 'documents': [
                 {'url': 'https://prefeitura.pbh.gov.br/edital-2022.pdf', 'sha256': 'unchanged-original-pdf',
                  'status': 'extracted', 'kind': 'edital', 'media_type': 'application/pdf', 'evidence': [
                      {'page': 1, 'passage': 'Concurso Público para provimento de Analista de Políticas Públicas — Serviço Social e Psicologia'},
                      {'page': 13, 'passage': 'autorizada pela Coordenação deste concurso público.'}]}]})]}
        run_id = self.repo.record_source_run('bh', result)
        observation = self.repo.source_observations(run_id)[0]
        payload = {key: value for key, value in observation.items() if key not in ('id', 'run_id')}
        payload['assessment'].update(version=1, category='unconfirmed', auto_publish=True, missing=[])
        payload['assessment']['fields']['status'] = 'authorized'
        # Seed the persisted v1 decision that existed before the corrected classifier was deployed.
        with self.repo.connection() as db:
            db.execute('UPDATE source_observations SET payload=? WHERE rowid=?',
                       (json.dumps(payload, ensure_ascii=False), observation['id']))
        item = Opportunity(automatic_id('bh', observation), observation['title'], observation['institution'],
                           'municipal', 'authorized', 'unconfirmed', None, 'unknown', 'concurso',
                           result['observations'][0]['documents'][0]['url'], observation_id=observation['id'],
                           verification=verification)
        self.assertTrue(self.repo.put_reviewed_opportunity(item))
        return result, item

    def test_classifier_upgrade_demotes_old_auto_authorization_with_unchanged_pdf(self):
        result, item = self._seed_version_one_authorization()
        self.assertEqual(self.repo.catalog()[0]['status'], 'authorized')
        self.repo.record_source_run('bh', result)
        self.assertEqual(self.repo.catalog(), [])
        self.assertEqual(self.repo.opportunity(item.id)['category'], 'review')
        self.assertTrue(self.repo.opportunity(item.id)['requires_review'])
        self.assertEqual(self.repo.opportunity_history(item.id)[-1]['category'], 'review')

    def test_classifier_upgrade_does_not_demote_same_hash_after_failed_extraction(self):
        result, item = self._seed_version_one_authorization()
        result['observations'][0]['documents'][0].update(status='extraction_failed', evidence=[], error='ExtractionError')
        self.repo.record_source_run('bh', result)
        self.assertEqual(self.repo.catalog()[0]['id'], item.id)
        self.assertEqual(self.repo.catalog()[0]['status'], 'authorized')

    def test_classifier_upgrade_preserves_human_review_of_unchanged_document(self):
        result, item = self._seed_version_one_authorization(verification='reviewed')
        self.repo.record_source_run('bh', result)
        self.assertEqual(self.repo.catalog()[0]['id'], item.id)
        self.assertEqual(self.repo.catalog()[0]['verification'], 'reviewed')

    def test_distinct_mgi_acts_sharing_workbook_citation_both_publish(self):
        result = self._mgi_result(['https://www.in.gov.br/web/dou/-/portaria-a',
                                   'https://www.in.gov.br/web/dou/-/portaria-b'])
        self.repo.record_source_run('mgi', result)
        self.assertEqual(len(self.repo.catalog()), 2)
        self.assertEqual({item['source_url'] for item in self.repo.catalog()},
                         {'https://www.gov.br/gestao/autorizacoes.xlsx'})

    def test_mgi_rows_without_act_links_have_distinct_canonical_identities(self):
        workbook = 'https://www.gov.br/gestao/autorizacoes.xlsx'
        result = self._mgi_result([workbook, workbook])
        self.repo.record_source_run('mgi', result)
        records = self.repo.catalog()
        self.assertEqual(len(records), 2)
        self.assertEqual(len({item['id'] for item in records}), 2)
        self.repo.record_source_run('mgi', result)
        self.assertEqual(len(self.repo.catalog()), 2)

    def test_workbook_row_history_cannot_mix_anpd_with_another_authorization(self):
        workbook = 'https://www.gov.br/gestao/autorizacoes.xlsx'
        result = self._mgi_result([workbook, workbook])
        result['observations'][0]['institution'] = 'Agência Nacional de Proteção de Dados - ANPD'
        self.repo.record_source_run('mgi', result)
        record = next(item for item in self.repo.catalog() if 'ANPD' in item['institution'])
        self.assertEqual(len(self.repo.opportunity_observations(record['id'])), 1)
        result['checked_at'] = '2026-10-31T12:01:00Z'
        result['observations'][0]['excerpt'] += ' Atualização oficial.'
        self.repo.record_source_run('mgi', result)
        history = self.repo.opportunity_observations(record['id'])
        self.assertEqual(len(history), 2)
        self.assertEqual({item['row'] for item in history}, {'2'})
        public = next(item for item in self.repo.public_records() if item['id'] == record['id'])
        self.assertEqual(public['search_aliases'], ['ANPD'])
        self.assertEqual(public['lifecycle']['stage'], 'authorized')

    def test_public_lifecycle_uses_later_matching_documents_without_replacing_reviewed_fields(self):
        opening = self._opening_result()
        origin = {'act_isolated': True, 'notice_identifiers': [{'identifier': '01/2026'}]}
        opening['observations'][0].update(diary_origin=origin, notice_identifiers=origin['notice_identifiers'])
        self.repo.record_source_run('bh', opening)
        original = self.repo.catalog()[0]
        reviewed = Opportunity(**{key: value for key, value in original.items() if key not in ('category', 'revision')})
        self.repo.put_reviewed_opportunity(replace(reviewed, title='Título revisado', verification='reviewed'), original['revision'])
        later = self._opening_result()
        later['checked_at'] = '2026-10-31T12:01:00Z'
        later['observations'][0].update(diary_origin=origin, notice_identifiers=origin['notice_identifiers'])
        later['observations'][0]['documents'] = [{'url': 'https://prefeitura.pbh.gov.br/final.pdf',
            'status': 'extracted', 'kind': 'homologation', 'sha256': 'later-final',
            'media_type': 'application/pdf',
            'pages': [{'page': 1, 'text': 'EDITAL 20/2026 DE HOMOLOGAÇÃO. Homologa o resultado final do concurso público regido pelo Edital 01/2026.'}]}]
        self.repo.record_source_run('bh', later)
        public = self.repo.public_records()[0]
        self.assertEqual(public['title'], 'Título revisado')
        self.assertEqual(public['source_url'], original['source_url'])
        self.assertEqual(public['lifecycle']['stage'], 'finalized')
        self.assertEqual(public['lifecycle']['evidence']['finalization'][0]['source_url'],
                         'https://prefeitura.pbh.gov.br/final.pdf')
        later['checked_at'] = '2026-10-31T12:02:00Z'
        later['observations'][0]['documents'][0]['pages'][0]['text'] = later['observations'][0]['documents'][0]['pages'][0]['text'].replace('01/2026', '02/2026')
        self.repo.record_source_run('bh', later)
        self.assertNotEqual(self.repo.public_records()[0]['lifecycle']['stage'], 'finalized')

    def test_changed_automatic_observation_does_not_duplicate_human_canonical_record(self):
        result = self._mgi_result(['https://www.in.gov.br/web/dou/-/portaria-a'])
        result['observations'][0]['excerpt'] = 'Cargos: não informado.'
        run = self.repo.record_source_run('mgi', result)
        observation = self.repo.source_observations(run)[0]
        self.repo.put_reviewed_opportunity(replace(
            self.item, id='human', jurisdiction='federal', status='authorized', role_status='unconfirmed',
            workplace=None, regime='unknown', source_url=observation['workbook_url'], observation_id=observation['id']))
        result['observations'][0]['excerpt'] = 'Cargos: não informado. Tipo: Concurso Público.'
        self.repo.record_source_run('mgi', result)
        self.assertEqual([item['id'] for item in self.repo.catalog()], ['human'])
        self.assertEqual(self.repo.catalog()[0]['verification'], 'reviewed')

    def test_sessions_and_profiles_are_isolated_and_persist(self):
        token = self.repo.login('alice', 'first')
        self.assertIsNotNone(token)
        self.assertIsNone(self.repo.login('alice', 'second'))
        self.assertEqual(self.repo.session_user(token)['id'], self.alice)
        self.repo.set_profile(self.alice, 'perfil privado')
        self.assertEqual(self.repo.get_profile(self.bob), '')
        self.assertEqual(LocalRepository(self.repo.path).get_profile(self.alice), 'perfil privado')
        self.repo.logout(token)
        self.assertIsNone(self.repo.session_user(token))

    def test_source_runs_persist_observations_without_publishing(self):
        result = {'source': 'dou', 'status': 'partial', 'checked_at': '2026-01-01T00:00:00Z',
                  'observations': [{'title': 'Aviso', 'url': 'https://example.org'}]}
        run_id = self.repo.record_source_run('dou', result)
        self.assertEqual(self.repo.source_runs()[0]['id'], run_id)
        self.assertEqual(self.repo.source_observations()[0]['title'], 'Aviso')
        self.assertEqual(self.repo.catalog(), [])

    def test_document_changes_survive_failed_checks_and_repeat_runs(self):
        result = {'source': 'dou', 'status': 'partial', 'checked_at': '2026-01-01',
                  'observations': [configured_observation({'url': 'https://example.org', 'documents': [
                      {'url': 'https://example.org/edital.pdf', 'sha256': 'first'}]})]}
        self.repo.record_source_run('dou', result)
        self.repo.record_source_run('dou', result)
        result['observations'][0]['documents'] = []
        self.repo.record_source_run('dou', result)
        result['observations'][0]['documents'] = [{'url': 'https://example.org/edital.pdf', 'sha256': 'second'}]
        self.repo.record_source_run('dou', result)
        changes = self.repo.source_changes()
        self.assertEqual([item['change'] for item in changes], ['changed', 'new'])
        self.assertEqual(changes[0]['previous_sha256'], 'first')
        self.assertEqual(changes[0]['sha256'], 'second')

    def test_revision_guard_rejects_stale_and_missing_expectations(self):
        self.assertTrue(self.repo.put_reviewed_opportunity(self.item))
        initial = self.repo.public_records()[0]['revision']
        self.assertFalse(self.repo.put_reviewed_opportunity(replace(self.item, title='No expectation')))
        self.assertTrue(self.repo.put_reviewed_opportunity(replace(self.item, title='Updated'), initial))
        self.assertFalse(self.repo.put_reviewed_opportunity(replace(self.item, title='Stale'), initial))
        self.assertEqual(self.repo.catalog()[0]['title'], 'Updated')
        self.assertEqual(len(self.repo.opportunity_history(self.item.id)), 2)

    def test_document_checkpoint_advances_despite_individual_errors_but_not_failed_source(self):
        result = {'source': 'dou', 'status': 'partial', 'checked_at': '2026-01-01',
                  'observations': [], 'document_batch': {'next_offset': 3}}
        initial = self.repo.source_checkpoint('dou')
        self.repo.record_source_run('dou', result, expected_checkpoint=initial)
        current = self.repo.source_checkpoint('dou')
        self.assertEqual(current, {'offset': 3, 'generation': 1, 'search_cursor': None})
        result['status'] = 'failed'
        self.repo.record_source_run('dou', result, expected_checkpoint=current)
        self.assertEqual(self.repo.source_checkpoint('dou'), current)
        result['status'] = 'partial'
        result['observations'] = [{'url': 'https://example.org', 'document_errors': [{'url': 'https://example.org'}]}]
        self.repo.record_source_run('dou', result, expected_checkpoint=current)
        current = {'offset': 3, 'generation': 2, 'search_cursor': None}
        self.assertEqual(self.repo.source_checkpoint('dou'), current)
        result['observations'] = []
        result['document_batch']['next_offset'] = 0
        self.repo.record_source_run('dou', result, expected_checkpoint=current)
        wrapped = {'offset': 0, 'generation': 3, 'search_cursor': None}
        self.assertEqual(self.repo.source_checkpoint('dou'), wrapped)
        result['document_batch']['next_offset'] = 2
        self.repo.record_source_run('dou', result, expected_checkpoint=initial)
        self.assertEqual(self.repo.source_checkpoint('dou'), wrapped)
        self.assertEqual(LocalRepository(self.repo.path).source_checkpoint('dou'), wrapped)

    def test_document_backoff_persists_and_success_clears_only_recovered_url(self):
        result = {'source': 'dou', 'status': 'partial', 'checked_at': '2026-10-31T12:00:00Z',
                  'observations': [{'url': 'https://example.org', 'document_errors': [
                      {'url': 'https://example.org/broken.pdf', 'error': 'HTTP 404'},
                      {'url': 'https://example.org/other.pdf', 'error': 'HTTP 503'}]}]}
        self.repo.record_source_run('dou', result)
        now = datetime(2026, 10, 31, 12, 5, tzinfo=timezone.utc)
        deferred = self.repo.document_retry_after('dou', now)
        self.assertEqual(deferred['https://example.org/broken.pdf'], '2026-10-31T12:15:00+00:00')
        self.assertEqual(LocalRepository(self.repo.path).document_retry_after('dou', now), deferred)
        result['checked_at'] = '2026-10-31T12:15:00Z'
        self.repo.record_source_run('dou', result)
        self.assertEqual(self.repo.document_retry_after('dou', now)['https://example.org/broken.pdf'],
                         '2026-10-31T12:45:00+00:00')
        result['observations'][0] = configured_observation({'url': 'https://example.org', 'documents': [
            {'url': 'https://example.org/broken.pdf', 'status': 'extracted', 'sha256': 'fixed'}]})
        self.repo.record_source_run('dou', result)
        self.assertEqual(set(self.repo.document_retry_after('dou', now)), {'https://example.org/other.pdf'})
        self.assertEqual(self.repo.document_retry_after('dou', datetime(2026, 11, 1, tzinfo=timezone.utc)), {})

    def test_search_and_linked_document_checkpoints_survive_restart(self):
        cursor = {'kind': 'dou', 'page': 2, 'start': '2026-10-24', 'end': '2026-10-31'}
        result = {'source': 'dou', 'status': 'partial', 'checked_at': '2026-10-31',
                  'observations': [{'url': 'https://example.org', 'linked_document_batch': {'next_offset': 8},
                                    'discovery_cursor': {'pending': ['https://example.org/banca'], 'visited': ['https://example.org']},
                                    'document_inventory': [{'url': 'https://example.org/edital.pdf', 'kind': 'edital',
                                                            'label': 'Edital', 'discovered_from': 'https://example.org'}]}],
                  'document_batch': {'next_offset': 0}, 'search_batch': {'next_cursor': cursor}}
        self.repo.record_source_run('dou', result, expected_checkpoint=self.repo.source_checkpoint('dou'))
        copied = LocalRepository(self.repo.path)
        self.assertEqual(copied.source_checkpoint('dou')['search_cursor'], cursor)
        self.assertEqual(copied.linked_document_offsets('dou'), {'https://example.org': 8})
        self.assertEqual(copied.discovery_cursors('dou'), {'https://example.org': result['observations'][0]['discovery_cursor']})
        copied.record_source_run('dou', {'source': 'dou', 'status': 'partial', 'checked_at': '2026-10-31T12:00:00Z',
                                         'observations': [{'url': 'https://example.org', 'title': 'Latest parent metadata'}]})
        pending = copied.pending_observations('dou')
        self.assertEqual(pending[0]['title'], 'Latest parent metadata')
        self.assertEqual(pending[0]['document_inventory'], result['observations'][0]['document_inventory'])

    def test_retry_only_parent_is_retained_when_final_linked_download_failed(self):
        result = {'source': 'dou', 'status': 'partial', 'checked_at': '2026-10-31T12:00:00Z',
                  'document_batch': {'next_offset': 0}, 'observations': [
                      {'url': 'https://example.org/parent', 'title': 'Original parent',
                       'linked_document_batch': {'next_offset': 0}, 'discovery_cursor': None,
                       'document_errors': [{'url': 'https://example.org/edital.pdf', 'error': 'HTTP 503'}],
                       'document_inventory': [{'url': 'https://example.org/edital.pdf', 'kind': 'edital',
                                               'label': 'Edital', 'discovered_from': 'https://example.org/parent'}]}]}
        self.repo.record_source_run('dou', result, expected_checkpoint=self.repo.source_checkpoint('dou'))
        self.assertEqual(self.repo.linked_document_offsets('dou'), {'https://example.org/parent': 0})
        self.assertEqual(self.repo.discovery_cursors('dou'), {})
        pending = self.repo.pending_observations('dou')
        self.assertEqual([item['url'] for item in pending], ['https://example.org/parent'])
        self.assertEqual(pending[0]['pending_retry_urls'], ['https://example.org/edital.pdf'])
        self.assertEqual(pending[0]['document_inventory'], result['observations'][0]['document_inventory'])

    def test_old_general_collection_queues_pause_without_erasing_their_archived_failures(self):
        parent = 'https://prefeitura.pbh.gov.br/concurso-2019/'
        document = parent + 'edital-01-2019.pdf'
        observation = {'url': parent, 'title': 'Concurso 2019', 'linked_document_batch': {'next_offset': 8},
                       'discovery_cursor': {'pending': [document], 'visited': [], 'inventory': []},
                       'document_errors': [{'url': document, 'error': 'HTTP 503'}]}
        for source in ('bh', 'history'):
            self.repo.record_source_run(source, {'source': source, 'status': 'partial',
                'checked_at': '2026-10-31T12:00:00Z', 'document_batch': {'next_offset': 0},
                'observations': [observation]}, expected_checkpoint=self.repo.source_checkpoint(source))
        self.assertEqual(self.repo.pending_observations('bh'), [])
        self.assertEqual(self.repo.linked_document_offsets('bh'), {})
        self.assertEqual(self.repo.discovery_cursors('bh'), {})
        self.assertEqual(self.repo.document_retry_after('bh', datetime(2026, 10, 31, 12, 1, tzinfo=timezone.utc)), {})
        self.assertEqual(len(self.repo.pending_observations('history')), 1)
        self.assertEqual(self.repo.linked_document_offsets('history'), {parent: 8})
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM source_document_retries WHERE source_id=?', ('bh',)).fetchone()[0], 1)
        self.assertEqual(len(self.repo.source_observations()), 2)

    def test_automatic_publication_retains_reviewed_edits_and_full_page_history(self):
        page_text = ('EDITAL DE ABERTURA DO CONCURSO PÚBLICO Nº 01/2026. '
                     'Cargo: Analista de Tecnologia da Informação. '
                     'Regime celetista. Inscrições até 17/11/2099. conteúdo para consulta')
        observation = configured_observation({'title': 'Edital TI', 'url': 'https://prefeitura.pbh.gov.br/concurso',
                       'institution': 'Prefeitura de Belo Horizonte', 'documents': [{
                           'url': 'https://prefeitura.pbh.gov.br/edital.pdf', 'status': 'extracted', 'sha256': 'first', 'kind': 'edital',
                           'pages': [{'page': 1, 'text': page_text}], 'evidence': [
                               {'passage': 'Concurso Público. Cargo: Analista de Tecnologia da Informação', 'page': 1},
                               {'passage': 'Regime celetista. Inscrições até 17/11/2099', 'page': 1}]}]})
        result = {'source': 'bh', 'status': 'partial', 'checked_at': '2026-10-31', 'observations': [observation]}
        self.repo.record_source_run('bh', result)
        item = self.repo.catalog()[0]
        self.assertEqual(item['verification'], 'automatic_evidence')
        self.assertEqual(item['category'], 'confirmed')
        item_id, revision = item['id'], item['revision']
        original_title = item['title']
        stale = Opportunity(**{key: value for key, value in item.items() if key not in ('revision', 'category')})
        self.repo.record_source_run('bh', result)
        self.assertEqual(self.repo.catalog()[0]['revision'], revision)
        self.assertFalse(self.repo.put_reviewed_opportunity(replace(stale, title='Stale automated update'), automatic=True))
        result['checked_at'] = '2026-10-30'
        observation['title'] = 'An older request finished late'
        self.repo.record_source_run('bh', result)
        self.assertEqual(self.repo.catalog()[0]['title'], original_title)
        result['checked_at'] = '2026-10-31'
        observation['title'] = 'Edital TI'
        self.assertEqual(len(self.repo.opportunity_observations(item_id)), 3)
        self.assertEqual(self.repo.opportunity_observations(item_id)[0]['documents'][0]['pages'][0]['text'],
                         page_text)
        payload = {key: value for key, value in self.repo.catalog()[0].items() if key not in ('revision', 'category')}
        self.assertTrue(self.repo.put_reviewed_opportunity(
            replace(Opportunity(**payload), title='Revisado pelo administrador', verification='reviewed'), revision))
        observation['title'] = 'Mudança automatizada'
        self.repo.record_source_run('bh', result)
        self.assertEqual(self.repo.catalog()[0]['title'], 'Revisado pelo administrador')

    def test_changed_unreadable_evidence_and_failed_fetch_preserve_verified_record(self):
        result = {'source': 'bh', 'status': 'partial', 'checked_at': '2026-10-31',
                  'observations': [configured_observation({'title': 'Edital', 'url': 'https://prefeitura.pbh.gov.br/concurso',
                                    'documents': [{'url': 'https://example.org/edital', 'status': 'extracted',
                                                   'sha256': 'first', 'evidence': []}]})]}
        run = self.repo.record_source_run('bh', result)
        observation = self.repo.source_observations(run)[0]
        from app.assessment import automatic_id
        item = replace(self.item, id=automatic_id('bh', observation), observation_id=observation['id'],
                       verification='automatic_evidence')
        self.repo.put_reviewed_opportunity(item)
        result['observations'][0]['documents'] = []
        result['observations'][0]['document_errors'] = [{'url': item.source_url, 'error': 'HTTP 503'}]
        self.repo.record_source_run('bh', result)
        self.assertEqual(len(self.repo.catalog()), 1)
        result['observations'][0]['documents'] = [{'url': item.source_url, 'status': 'needs_ocr',
                                                  'sha256': 'changed', 'evidence': []}]
        self.repo.record_source_run('bh', result)
        self.assertEqual(self.repo.catalog()[0]['id'], item.id)
        self.assertEqual(self.repo.opportunity_history(item.id)[-1]['category'], 'confirmed')
        target = self.repo.opportunity(item.id)
        self.assertFalse(target['requires_review'])
        self.assertEqual(target['category'], 'confirmed')
        repaired = replace(Opportunity(**{key: value for key, value in target.items() if key not in ('revision', 'category')}),
                           requires_review=False, verification='reviewed')
        self.assertTrue(self.repo.put_reviewed_opportunity(repaired, target['revision']))
        self.assertEqual(self.repo.catalog()[0]['verification'], 'reviewed')

    def test_history_documents_attach_to_focus_without_entering_public_catalog(self):
        self.repo.put_reviewed_opportunity(self.item)
        result = {'source': 'history', 'status': 'partial', 'checked_at': '2026-10-31',
                  'observations': [configured_observation({'title': 'Prova similar', 'url': 'https://example.org/past-exam',
                                    'focus_opportunity_id': self.item.id, 'relationship': 'similar',
                                    'documents': [{'url': 'https://example.org/exam.pdf', 'sha256': 'exam', 'kind': 'exam'}]}),
                                   {'title': 'Outro concurso', 'url': 'https://example.org/unrelated',
                                    'focus_opportunity_id': 'another'}]}
        self.repo.record_source_run('history', result)
        observations = self.repo.opportunity_observations(self.item.id)
        self.assertEqual([item['title'] for item in observations], ['Prova similar'])
        self.assertEqual(len(self.repo.catalog()), 1)

    def test_source_status_keeps_partial_contact_after_many_failures(self):
        result = {'source': 'dou', 'status': 'partial', 'checked_at': '2026-01-01T00:00:00Z',
                  'limitation': 'partial coverage', 'observations': []}
        self.repo.record_source_run('dou', result)
        result.update(status='failed', checked_at='2026-01-02T00:00:00Z')
        for _ in range(101):
            self.repo.record_source_run('dou', result)
        status = self.repo.source_status()[0]
        self.assertEqual(status['last_attempt']['status'], 'failed')
        self.assertEqual(status['last_success']['status'], 'partial')
        self.assertEqual(status['last_success']['limitation'], 'partial coverage')

    def test_duplicate_reviews_and_repeated_observations_keep_run_history(self):
        result = {'source': 'dou', 'status': 'partial', 'checked_at': '2026-01-01T00:00:00Z',
                  'observations': [{'title': 'Aviso', 'url': 'https://example.org'}]}
        first_run = self.repo.record_source_run('dou', result)
        first = self.repo.source_observations(first_run)[0]
        reviewed = replace(self.item, observation_id=first['id'])
        self.assertTrue(self.repo.put_reviewed_opportunity(reviewed))
        self.assertFalse(self.repo.put_reviewed_opportunity(replace(reviewed, id='duplicate')))
        second_run = self.repo.record_source_run('dou', result)
        self.assertEqual(self.repo.source_observations(second_run), [])
        self.assertEqual(self.repo.source_run(second_run)['deduplicated_observations_count'], 1)
        self.assertEqual(len(self.repo.source_observations()), 1)
        self.assertEqual(len(self.repo.source_runs()), 2)
        self.assertEqual(len(self.repo.catalog()), 1)

    def test_metadata_dedup_retains_changed_publications_and_every_fresh_document(self):
        item = {'url': 'https://example.org/act', 'title': 'Initial title'}
        result = {'source': 'dou', 'status': 'partial', 'checked_at': '2026-10-31T12:00:00Z', 'observations': [item]}
        self.repo.record_source_run('dou', result)
        changed = self.repo.record_source_run('dou', {**result, 'observations': [{**item, 'title': 'Corrected title'}]})
        self.assertEqual(len(self.repo.source_observations(changed)), 1)
        enriched = {**result, 'observations': [{**item, 'documents': [
            {'url': 'https://example.org/edital.pdf', 'sha256': 'same-bytes', 'status': 'extracted'}]}]}
        first = self.repo.record_source_run('dou', enriched)
        second = self.repo.record_source_run('dou', enriched)
        self.assertEqual(len(self.repo.source_observations(first)), 1)
        self.assertEqual(len(self.repo.source_observations(second)), 1)

    def test_completed_child_offsets_refresh_by_epoch_while_pending_children_always_resume(self):
        yesterday = {'source': 'mg', 'status': 'partial', 'checked_at': '2026-10-30T12:00:00Z',
                     'document_batch': {'next_offset': 0}, 'observations': [
                         {'url': 'https://example.org/completed', 'linked_document_batch': {'next_offset': 0}, 'discovery_cursor': None},
                         {'url': 'https://example.org/tail', 'linked_document_batch': {'next_offset': 8}},
                         {'url': 'https://example.org/discovery', 'linked_document_batch': {'next_offset': 0},
                          'discovery_cursor': {'pending': ['https://example.org/child'], 'visited': [], 'inventory': [], 'banks': []}}]}
        self.repo.record_source_run('mg', yesterday, expected_checkpoint=self.repo.source_checkpoint('mg'))
        today = {**yesterday, 'checked_at': '2026-10-31T12:00:00Z', 'observations': [
            {'url': 'https://example.org/today', 'linked_document_batch': {'next_offset': 0}, 'discovery_cursor': None}]}
        self.repo.record_source_run('mg', today, expected_checkpoint=self.repo.source_checkpoint('mg'))
        restarted = LocalRepository(self.repo.path)
        self.assertEqual(restarted.linked_document_offsets('mg', since='2026-10-31'), {
            'https://example.org/today': 0, 'https://example.org/tail': 8, 'https://example.org/discovery': 0})
        self.assertEqual(len(restarted.linked_document_offsets('mg')), 4)
        self.assertEqual(restarted.linked_document_offsets('mg', since='2026-11-01'), {
            'https://example.org/tail': 8, 'https://example.org/discovery': 0})

    def test_late_backfill_cannot_rewind_manual_progress_versions_or_retry_clock(self):
        from app.scheduler import initial_backfill
        from datetime import date
        parent, url = 'https://example.org/parent', 'https://example.org/notice.pdf'
        newer = {'source': 'mg', 'status': 'partial', 'checked_at': '2026-10-31T12:02:00Z',
                 'document_batch': {'next_offset': 0}, 'observations': [
                     configured_observation({'url': parent, 'linked_document_batch': {'next_offset': 0}, 'discovery_cursor': None,
                      'documents': [{'url': url, 'sha256': 'current-bytes', 'status': 'extracted'}]})]}
        self.repo.record_source_run('mg', newer, expected_checkpoint=self.repo.source_checkpoint('mg'))
        older = {**newer, 'checked_at': '2026-10-31T12:00:00Z', 'collection_mode': 'backfill',
                 'backfill_state': initial_backfill('mg', date(2026, 10, 31)), 'document_batch': {'next_offset': 10},
                 'observations': [configured_observation({'url': parent, 'linked_document_batch': {'next_offset': 8},
                     'discovery_cursor': {'pending': ['https://example.org/old-child']},
                     'documents': [{'url': url, 'sha256': 'stale-bytes', 'status': 'extraction_failed'}]})]}
        self.repo.record_source_run('mg', older, expected_checkpoint=self.repo.source_checkpoint('backfill:mg'), checkpoint_source_id='backfill:mg')
        self.assertEqual(self.repo.linked_document_offsets('mg')[parent], 0)
        self.assertEqual(self.repo.discovery_cursors('mg'), {})
        self.assertEqual(self.repo.source_checkpoint('backfill:mg')['offset'], 10)
        self.assertEqual(len(self.repo.source_changes()), 1)
        self.assertEqual(self.repo.document_retry_after('mg', datetime(2026, 10, 31, 12, tzinfo=timezone.utc)), {})
        failure = {**newer, 'checked_at': '2026-10-31T12:03:00Z', 'observations': [
            configured_observation({'url': parent, 'document_errors': [{'url': url, 'error': 'New extraction failure'}],
             'documents': [{'url': url, 'sha256': 'new-failed-bytes', 'status': 'extraction_failed'}]})]}
        self.repo.record_source_run('mg', failure)
        self.repo.record_source_run('mg', {**newer, 'checked_at': '2026-10-31T12:01:00Z'})
        status = self.repo.source_status()[0]
        self.assertEqual(status['last_attempt']['checked_at'], '2026-10-31T12:03:00Z')
        self.assertEqual(status['document_retries'][0]['attempts'], 1)
        with self.repo.connection() as db:
            current = db.execute('SELECT sha256 FROM source_document_versions WHERE source_id=? AND url=?', ('mg', url)).fetchone()
        self.assertEqual(current['sha256'], 'new-failed-bytes')

    def test_coverage_counts_unique_publications_documents_and_sibling_acts(self):
        edition = 'https://example.org/journal'
        document = {'url': 'https://example.org/edital.pdf', 'sha256': 'same-bytes', 'status': 'extracted'}
        items = [configured_observation({'url': edition + '#act-' + str(number), 'title': 'Ato', 'parent_url': edition,
                  'act_isolated': True, 'contest_key': 'issuer:edital-' + str(number),
                  'diary_origin': {'act_url': edition + '#act-' + str(number)}, 'documents': [document]})
                 for number in range(2)]
        del items[1]['act_isolated']
        items[1]['diary_origin']['act_isolated'] = True
        result = {'source': 'mg', 'status': 'partial', 'checked_at': '2026-10-31T12:00:00Z', 'observations': items}
        self.repo.record_source_run('mg', result)
        self.repo.record_source_run('mg', result)
        coverage = self.repo.collection_coverage()
        self.assertEqual(coverage['unique_publications'], 2)
        self.assertEqual(coverage['isolated_acts'], 2)
        self.assertEqual(coverage['unique_documents'], 1)
        self.assertEqual(coverage['extracted_documents'], 1)
        self.assertEqual(coverage['identified_contests'], 2)
        self.assertTrue(all(count <= 2 for count in coverage['review_reasons'].values()))

    def test_coverage_it_leads_exclude_study_archives_and_simplified_selections(self):
        self.repo.record_source_run('bh', self._opening_result())
        history = self._opening_result('history')
        history['observations'][0]['source_definition']['role'] = 'history'
        self.repo.record_source_run('history', history)
        temporary = self._opening_result('bh', 'https://prefeitura.pbh.gov.br/temporary')
        temporary['observations'][0]['documents'][0]['pages'][0]['text'] += ' Processo seletivo simplificado.'
        self.repo.record_source_run('bh', temporary)
        coverage = self.repo.collection_coverage()
        self.assertEqual(coverage['confirmed_it_leads'], 1)

    def test_user_owned_documents_and_saved_records(self):
        self.repo.put_reviewed_opportunity(self.item)
        self.assertTrue(self.repo.save(self.alice, '1'))
        self.assertFalse(self.repo.save(self.alice, 'missing'))
        self.assertEqual(self.repo.saved(self.bob), [])
        self.repo.add_document(self.alice, 'doc1', 'PDF', '/tmp/doc1')
        self.assertFalse(self.repo.set_pages(self.bob, 'doc1', [{'page': 1, 'text': 'private'}]))
        self.assertEqual(self.repo.documents(self.bob), [])
        self.assertTrue(self.repo.set_pages(self.alice, 'doc1', [{'page': 1, 'text': 'private'}]))
        self.assertEqual(self.repo.documents(self.alice)[0]['pages'][0]['text'], 'private')
        self.assertEqual(self.repo.catalog()[0]['category'], 'confirmed')


if __name__ == '__main__':
    unittest.main()
