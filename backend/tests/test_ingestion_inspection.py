import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from app.ingestion_listing import enumerate_listing, request_listing
from app.ingestion_registry import validate_reader_result
from app.ingestion_storage import transaction
from app.worker import process_job
from test_ingestion_admission import AdmissionAssertions
import test_ingestion_contracts as contracts


class InspectionAssertions:
    prepare = AdmissionAssertions.prepare
    record = AdmissionAssertions.record

    def candidate(self, selector=True, url=None, institution='Instituto de Pesquisa'):
        self.prepare(institution=institution)
        if selector:
            entry = self.registry.get(self.source)
            entry['definition']['config']['document'] = {'html_tag': 'main'}
            self.registry.revise(entry, entry['revision'], 'inspection reader fixture')
            self.entry = self.registry.get(self.source)
            with transaction(self.repo) as db:
                validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        definition = {**self.entry['definition'], 'registry_id': self.entry['id']}
        request_listing(self.repo, self.source, definition)
        item = self.record(title='Publicação sem identidade completa', excerpt='Detalhes no conteúdo oficial.', institution=institution,
                           **({'url': url} if url else {}))
        body = json.dumps({'items': [item], 'end': True}).encode()
        with patch('collectors.sources.fetch', return_value=body):
            enumerate_listing(self.repo, self.queue.claim(['ingestion_listing']))
        admission = self.queue.claim(['ingestion_admission'])
        self.assertEqual(process_job(self.repo, self.queue, admission, '/unused/catalog.json'), 'waiting_inspection')

    def run_inspection_fetch(self, body):
        job = self.queue.claim(['ingestion_inspection'])
        with patch('app.ingestion_inspection.fetch', return_value=body) as fetch:
            outcome = process_job(self.repo, self.queue, job, '/unused/catalog.json')
        return outcome, fetch.call_count

    def test_scoped_official_page_can_supply_one_unique_contest_identity(self):
        self.candidate()
        page = b'<html><main><h1>Concurso publico - Edital 01/2026</h1><p>Instituto de Pesquisa.</p></main></html>'
        self.assertEqual(self.run_inspection_fetch(page), ('awaiting_inspection_cpu', 1))
        job = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'inspection_verified')
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_admission']), '/unused/catalog.json'), 'admitted')
        with self.repo.connection() as db:
            record = db.execute('SELECT outcome,workspace_id,budget FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (record['workspace_id'],)).fetchone()[0])
            evidence = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
        self.assertEqual(record['outcome'], 'admitted')
        self.assertEqual(workspace['notice_id'], '1/2026')
        self.assertEqual(workspace['identity_evidence']['inspection']['sha256'], evidence['sha256'])
        self.assertEqual(json.loads(record['budget'])['page_fetches'], 1)
        self.assertEqual(json.loads(record['budget'])['active_seconds'], 30)
        from app.ingestion_workspace_text import workspace_chat_documents
        context = workspace_chat_documents(self.repo, workspace['id'])
        self.assertEqual(len(context['documents']), 1)
        self.assertIn('Edital 01/2026', context['documents'][0]['pages'][0]['text'])

    def test_publisher_wait_preserves_candidate_inspection_budget(self):
        import time
        from urllib.parse import urlsplit
        self.candidate()
        with self.repo.connection() as db:
            row = db.execute('SELECT budget,payload FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()
            before = row['budget']
            host = urlsplit(json.loads(row['payload'])['url']).hostname
            db.execute('INSERT INTO ingestion_http_hosts(host,blocked_until) VALUES (?,?)', (host, time.time() + 120))
        self.assertEqual(self.run_inspection_fetch(b'unused'), ('waiting_publisher', 0))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT budget FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()[0], before)

    def test_shorter_cpu_deadline_uses_only_its_reserved_budget(self):
        self.candidate()
        page = b'<html><main><h1>Concurso publico - Edital 01/2026</h1></main></html>'
        self.assertEqual(self.run_inspection_fetch(page), ('awaiting_inspection_cpu', 1))
        with self.repo.connection() as db:
            budget = json.loads(db.execute('SELECT budget FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()[0])
            budget['active_seconds'] = 110
            db.execute('UPDATE discovery_records SET budget=? WHERE source_id=?', (json.dumps(budget), self.source))
        job = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'inspection_verified')
        with self.repo.connection() as db:
            budget = json.loads(db.execute('SELECT budget FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()[0])
        self.assertEqual(budget['active_seconds'], 120)

    def test_exhausted_cpu_budget_is_not_reset(self):
        self.candidate()
        page = b'<html><main><h1>Concurso publico - Edital 01/2026</h1></main></html>'
        self.assertEqual(self.run_inspection_fetch(page), ('awaiting_inspection_cpu', 1))
        with self.repo.connection() as db:
            budget = json.loads(db.execute('SELECT budget FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()[0])
            budget['active_seconds'] = 120
            db.execute('UPDATE discovery_records SET budget=? WHERE source_id=?', (json.dumps(budget), self.source))
        job = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'inspection_incomplete')
        with self.repo.connection() as db:
            row = db.execute('SELECT budget FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()
            evidence = db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()
        self.assertEqual(json.loads(row['budget'])['active_seconds'], 120)
        self.assertEqual(json.loads(evidence['payload'])['reason'], 'inspection_budget_exhausted')

    def test_ambiguous_page_is_retained_without_creating_a_contest(self):
        self.candidate()
        page = b'<html><main><h1>Concurso publico - Edital 01/2026</h1><p>Edital 02/2026.</p></main></html>'
        self.assertEqual(self.run_inspection_fetch(page), ('awaiting_inspection_cpu', 1))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused/catalog.json'), 'inspection_incomplete')
        with self.repo.connection() as db:
            record = db.execute('SELECT outcome,workspace_id FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()
            evidence = db.execute('SELECT state,payload FROM ingestion_inspection_evidence').fetchone()
        self.assertEqual((record['outcome'], record['workspace_id']), ('inspection_incomplete', None))
        self.assertEqual(evidence['state'], 'incomplete')
        self.assertEqual(json.loads(evidence['payload'])['reason'], 'inspection_identity_ambiguous')
        self.assertIsNone(self.queue.claim(['ingestion_admission']))

    def test_generic_heading_cannot_admit_a_single_contest_link(self):
        self.candidate()
        page = b'<html><main><h1>Concurso publico</h1><p>Edital 01/2026</p></main></html>'
        self.assertEqual(self.run_inspection_fetch(page), ('awaiting_inspection_cpu', 1))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused/catalog.json'), 'inspection_incomplete')
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT workspace_id FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()[0])

    def test_institution_page_retains_authorization_quantity_without_inventing_an_edital(self):
        self.candidate()
        page = (b'<html><main><h1>Concurso publico</h1><p>O concurso foi autorizado pela Portaria 29/2025. '
                b'Sao 17 vagas para o cargo de Analista de Sistemas, conforme o ato.</p></main></html>')
        self.assertEqual(self.run_inspection_fetch(page), ('awaiting_inspection_cpu', 1))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']),
                                     '/unused/catalog.json'), 'inspection_incomplete')
        with self.repo.connection() as db:
            evidence = db.execute('SELECT state,payload FROM ingestion_inspection_evidence').fetchone()
            record = db.execute('SELECT revision,workspace_id FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()
        quantity, = json.loads(evidence['payload'])['authorization_quantities']
        self.assertEqual((quantity['reference'], quantity['total'], quantity['role']), ('29/2025', 17, 'analista de sistemas'))
        self.assertEqual((evidence['state'], record['revision'], record['workspace_id']), ('incomplete', 1, None))

    def test_retained_official_institution_page_yields_authorization_claim(self):
        from datetime import datetime, timedelta, timezone
        import gzip
        import hashlib
        from app.ingestion_authorization_claims import current_authorization_claims, require_authorization_claim_current
        from app.ingestion_record_context import evidence_context
        from app.ingestion_routes import RouteChanged
        self.candidate()
        class HttpBody(bytes):
            pass
        path = Path(__file__).parent / 'fixtures/c12-outside-cgu.html.gz'
        page = HttpBody(gzip.decompress(path.read_bytes()))
        page.http_evidence = {'content_type': 'text/html; charset=utf-8', 'sha256': hashlib.sha256(page).hexdigest()}
        self.assertEqual(self.run_inspection_fetch(page), ('awaiting_inspection_cpu', 1))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']),
                                     '/unused/catalog.json'), 'inspection_incomplete')
        with self.repo.connection() as db:
            evidence = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
            organization = db.execute('SELECT organization_id FROM ingestion_employer_names WHERE registry_id=?',
                                      (self.source,)).fetchone()[0]
        quantity, = evidence['authorization_quantities']
        self.assertEqual((quantity['reference'], quantity['total']), ('5093/2026', 60))
        now = datetime.now(timezone.utc) + timedelta(seconds=2)
        claims = current_authorization_claims(self.repo, organization, '5093/2026', now)
        self.assertEqual(claims['state'], 'available')
        self.assertEqual(claims['claims'][0]['quantity']['total'], 60)
        claim = claims['claims'][0]
        context = evidence_context(self.repo, claim['source_id'], claim['record_key'], claim['record_revision'], read_only=True)
        with transaction(self.repo) as db:
            require_authorization_claim_current(db, context, claim, now)
        from app.document_quality import POLICY_VERSION
        from app.ingestion_authorization_projection import authorization_claim_snapshot
        from app.ingestion_storage import encode
        workspace = {'id': 'allocation-edition', 'kind': 'edition', 'identity_state': 'confirmed',
                     'institution_id': organization, 'notice_id': '1/2026'}
        document = {'url': 'https://publisher.example.org/official.pdf', 'sha256': 'a' * 64, 'media_type': 'application/pdf'}
        page = {'page': 1, 'text': 'Edital 1/2026. Concurso publico autorizado pela Portaria 5093/2026.'}
        with transaction(self.repo) as db:
            db.execute('INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,?)',
                       ('allocation-auth', 'authorization:fixture', '{}', 0))
            db.execute('INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,?)',
                       (workspace['id'], 'edition:fixture', encode(workspace), 0))
            db.execute('INSERT INTO workspace_authorizations VALUES (?,?,?,?)',
                       ('authorization:fixture', 'allocation-auth', organization, encode({'reference': '5093/2026'})))
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                       ('a' * 64, 1, 'native', POLICY_VERSION, encode(page), encode({'accepted': True}), 0))
        inputs = [{'fact_document': document, 'unit_key': 'whole', 'fact_dependencies': [{'page': 1, 'stage': 'native'}]}]
        snapshots = authorization_claim_snapshot(self.repo, workspace, inputs, now)
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(snapshots[0]['claim']['quantity']['total'], 60)
        with transaction(self.repo) as db:
            require_authorization_claim_current(db, snapshots[0]['context'], snapshots[0]['claim'], now)
            from app.ingestion_authorizations import retain_authorization_links
            table = {'source_url': document['url'], 'document_sha256': document['sha256'], 'total': 60,
                     'rows': [{'row': 1, 'role': 'Cargo 1: Auditor Federal de Finanças e Controle (AFFC)', 'count': 60}]}
            links = retain_authorization_links(db, workspace,
                {**document, 'pages': [{**page, 'validation': {'accepted': True}}], 'allocation_tables': [table]},
                [snapshot['claim'] for snapshot in snapshots])
            self.assertEqual(links[0]['quantity_comparison'], {'state': 'equal', 'authorized': 60, 'allocated': 60})
            self.assertFalse(links[0]['allocation_complete'])
        with transaction(self.repo) as db, self.assertRaises(RouteChanged):
            require_authorization_claim_current(db, context, claim, now - timedelta(days=1))
        changed_inspection = {**evidence, 'reason': 'changed after claim lookup'}
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_inspection_evidence SET payload=? WHERE source_id=?',
                       (json.dumps(changed_inspection), self.source))
        with transaction(self.repo) as db, self.assertRaises(RouteChanged):
            require_authorization_claim_current(db, context, claim, now)
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_inspection_evidence SET payload=? WHERE source_id=?',
                       (json.dumps(evidence), self.source))
        historical = current_authorization_claims(self.repo, organization, '5093/2026', now - timedelta(days=1))
        self.assertEqual(historical['state'], 'unavailable')
        self.assertEqual(current_authorization_claims(self.repo, organization, '5092/2026', now)['state'], 'unavailable')
        self.assertEqual(current_authorization_claims(self.repo, 'another-organization', '5093/2026', now)['state'], 'unavailable')
        with self.repo.connection() as db:
            observed = db.execute('SELECT observed_at FROM authorization_quantity_claims').fetchone()[0]
            second = int(observed) - 10
            db.execute('UPDATE authorization_quantity_claims SET observed_at=?', (second + .75,))
        before = datetime.fromtimestamp(second + .25, timezone.utc)
        after = datetime.fromtimestamp(second + .9, timezone.utc)
        self.assertEqual(current_authorization_claims(self.repo, organization, '5093/2026', before)['state'], 'unavailable')
        self.assertEqual(current_authorization_claims(self.repo, organization, '5093/2026', after)['state'], 'available')
        with self.repo.connection() as db:
            db.execute('UPDATE authorization_quantity_claims SET observed_at=?', (observed,))
            db.execute('UPDATE discovery_records SET revision=revision+1 WHERE source_id=?', (self.source,))
        self.assertEqual(current_authorization_claims(self.repo, organization, '5093/2026', now)['state'], 'unavailable')
        with transaction(self.repo) as db, self.assertRaises(RouteChanged):
            require_authorization_claim_current(db, context, claim, now)
        with self.repo.connection() as db:
            db.execute('UPDATE discovery_records SET revision=revision-1 WHERE source_id=?', (self.source,))
        archive = Path(os.environ['DENTRO_SOURCE_ARCHIVE'], evidence['archive_key'])
        original = archive.read_bytes()
        archive.write_bytes(b'changed')
        self.assertEqual(current_authorization_claims(self.repo, organization, '5093/2026', now)['state'], 'unavailable')
        archive.write_bytes(original)
        self.assertEqual(current_authorization_claims(self.repo, organization, '5093/2026', now)['state'], 'available')
        entry = self.registry.get(self.source)
        entry['authority_status'] = 'rejected'
        self.registry.revise(entry, entry['revision'], 'isolated authority revocation')
        self.assertEqual(current_authorization_claims(self.repo, organization, '5093/2026', now)['state'], 'unavailable')
        with transaction(self.repo) as db, self.assertRaises(RouteChanged):
            require_authorization_claim_current(db, context, claim, now)

    def test_changed_archived_inspection_bytes_cannot_authorize_admission(self):
        self.candidate()
        page = b'<html><main><h1>Concurso publico - Edital 01/2026</h1></main></html>'
        self.assertEqual(self.run_inspection_fetch(page), ('awaiting_inspection_cpu', 1))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused/catalog.json'), 'inspection_verified')
        with self.repo.connection() as db:
            evidence = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
        Path(os.environ['DENTRO_SOURCE_ARCHIVE'], evidence['archive_key']).write_bytes(b'changed')
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_admission']), '/unused/catalog.json'), 'retry')
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT workspace_id FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()[0])

    def test_unconfigured_body_is_not_fetched_or_marked_as_excluded(self):
        self.candidate(selector=False)
        self.assertEqual(self.run_inspection_fetch(b''), ('inspection_incomplete', 0))
        with self.repo.connection() as db:
            record = db.execute('SELECT outcome,workspace_id,budget FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()
        self.assertEqual((record['outcome'], record['workspace_id']), ('inspection_incomplete', None))
        self.assertEqual(json.loads(record['budget'])['page_fetches'], 0)

    def test_reader_revocation_before_cpu_processing_fences_the_page(self):
        self.candidate()
        self.assertEqual(self.run_inspection_fetch(b'<html><main><h1>Concurso publico - Edital 01/2026</h1></main></html>'),
                         ('awaiting_inspection_cpu', 1))
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'blocked'})
        job = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'superseded')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT state FROM ingestion_inspection_evidence').fetchone()[0], 'fetched')

    def test_new_record_revision_during_inspection_retains_latest_admission(self):
        self.candidate()
        inspection = self.queue.claim(['ingestion_inspection'])
        definition = {**self.entry['definition'], 'registry_id': self.entry['id']}
        page = b'<html><main><h1>Concurso publico - Edital 01/2026</h1></main></html>'
        updated = self.record(title='Publicação atualizada', excerpt='Novos detalhes oficiais.')
        def fetch_while_record_changes(*args, **kwargs):
            request_listing(self.repo, self.source, definition, refresh_token='2026-11-04T12:00:00+00:00')
            body = json.dumps({'items': [updated], 'end': True}).encode()
            with patch('collectors.sources.fetch', return_value=body):
                enumerate_listing(self.repo, self.queue.claim(['ingestion_listing']))
            return page
        with patch('app.ingestion_inspection.fetch', side_effect=fetch_while_record_changes):
            self.assertEqual(process_job(self.repo, self.queue, inspection, '/unused/catalog.json'), 'superseded')
        current = self.queue.claim(['ingestion_admission'])
        self.assertIsNotNone(current)
        self.assertEqual(current['payload']['record_revision'], 2)


class InspectionSqliteTest(InspectionAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class InspectionPostgresTest(InspectionAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository


class InspectionTitleTest(unittest.TestCase):
    def test_declared_heading_level_keeps_the_same_concurso_identity_and_link_context(self):
        from app.ingestion_inspection_cpu import inspect_page
        body = (b'<section><h2>Concurso publico - Edital 01/2026</h2><h3>Documentos</h3>'
                b'<a href="/edital.pdf">Edital de abertura</a></section>')
        result = inspect_page(body, 'https://publisher.example.org/concurso', {'html_tag': 'section', 'title_tag': 'h2'})
        self.assertEqual(result['headings'], ['Concurso publico - Edital 01/2026'])
        self.assertEqual(result['links'][0]['headings'], ['Concurso publico - Edital 01/2026', 'Documentos'])

    def test_a_declared_title_level_is_not_replaced_with_an_unrelated_heading(self):
        from app.ingestion_inspection_cpu import inspect_page
        body = b'<section><h1>Concurso publico - Edital 02/2026</h1></section>'
        result = inspect_page(body, 'https://publisher.example.org/concurso', {'html_tag': 'section', 'title_tag': 'h2'})
        self.assertEqual(result['headings'], [])

    def test_invalid_subprocess_heading_selectors_are_rejected(self):
        from app.ingestion_inspection_cpu import inspect_page
        for selector in ([], {'html_tag': 'section', 'title_tag': 'div'}, {'html_tag': 'section', 'title_tag': None}):
            with self.subTest(selector=selector), self.assertRaises(ValueError):
                inspect_page(b'<section>Conteudo</section>', 'https://publisher.example.org/concurso', selector)
