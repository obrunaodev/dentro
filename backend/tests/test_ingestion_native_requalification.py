"""Retain accepted native previews even when their current identity interpretation is incomplete."""
import os
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event, current_thread
from unittest.mock import patch

import test_ingestion_cefet_canary as canary
import test_ingestion_menu_heads as menus
import test_ingestion_contracts as contracts
from app.ingestion_lead_proof import native_preview_pages
from test_ingestion_gazette import edition_pdf


class PreviewConnection:
    def __init__(self, connection, active, reached, release):
        self.connection, self.active, self.reached, self.release = connection, active, reached, release

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def execute(self, query, parameters=()):
        if (self.active['enabled'] and current_thread().name.startswith('native-race')
                and query.startswith('SELECT payload FROM ingestion_inspection_evidence')):
            self.active['reads'] += 1
            # Context resolution, fetched input and initial native validation
            # precede the separate failure transaction. Pause at that final read.
            if self.active['reads'] == 4:
                self.reached.set()
                if not self.release.wait(10):
                    raise TimeoutError('Newer preview was not committed at the DB boundary')
        return self.connection.execute(query, parameters)


class NativeRequalificationAssertions:
    setUp = canary.CefetCanarySqliteTest.setUp
    prepare = canary.CefetCanarySqliteTest.prepare
    record = canary.CefetCanarySqliteTest.record
    run_job = canary.CefetCanarySqliteTest.run_job
    archives = canary.CefetCanarySqliteTest.archives
    fixture = menus.MenuHeadSqliteTest.fixture
    native_pipeline = menus.MenuHeadSqliteTest.native_pipeline

    def retained_failure(self, pdf, reason, before_native=None, detail=None):
        outcome, evidence, context = self.native_pipeline(pdf, before_native, detail)
        self.assertEqual(outcome, 'inspection_incomplete')
        self.assertEqual(evidence['reason'], reason)
        self.assertIn('native', evidence['lead_pdf'])
        self.assertEqual(evidence['native_identity_policy'], 2)
        with self.repo.connection() as db:
            pages = native_preview_pages(db, evidence['lead_pdf'], context)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)
        return pages

    def test_wrong_issuer_retains_accepted_native_pages_and_exact_supervisor_receipt(self):
        pdf = edition_pdf([['EDITAL N. 2, DE 04 DE SETEMBRO DE 2024',
            'A OUTRA INSTITUICAO, torna publica a realizacao de concurso publico.',
            'Para provimento de cargos efetivos.']])
        pages = self.retained_failure(pdf, 'operative_employing_issuer_unconfirmed')
        self.assertIn('OUTRA INSTITUICAO', pages[0]['text'])

    def test_conflicting_notice_retains_valid_native_output_without_ownership(self):
        pdf = edition_pdf([['EDITAL N. 3, DE 04 DE SETEMBRO DE 2024',
            'A CEFET-MG, torna publica a realizacao de concurso publico.', 'Cargos efetivos.']])
        self.retained_failure(pdf, 'lead_official_row_header_conflict')

    def test_missing_current_issuer_keeps_native_evidence_unowned(self):
        def remove_name():
            entry = self.registry.get(self.source)
            entry.pop('institution_id', None)
            entry['authority_review']['verified_institution'] = None
            self.registry.revise(entry, entry['revision'], 'isolated missing current legal institution name')
        pdf = edition_pdf([['EDITAL N. 2, DE 04 DE SETEMBRO DE 2024',
            'A CEFET-MG, torna publica a realizacao de concurso publico.', 'Cargos efetivos.']])
        self.retained_failure(pdf, 'lead_current_institution_identity_missing', before_native=remove_name)

    def test_conflicting_publication_date_keeps_native_evidence_unowned(self):
        artifact, _ = self.archives()
        title = artifact['expected_candidates'][0]['title']
        url = json.loads((canary.ARTIFACT.parent / 'ingestion-v2-cefet-opening-canary.json').read_text())['requested_url']
        detail = ('<main><h2>' + title + '</h2><ul><li>11/10/2024: EDITAL N. 2, DE 04 DE SETEMBRO DE 2024'
            '<ul><li><a href="' + url + '">Formato PDF</a></li></ul></li></ul></main>').encode()
        pdf = edition_pdf([['Publicado em: 12/10/2024', 'EDITAL N. 2, DE 04 DE SETEMBRO DE 2024',
            'A CEFET-MG, torna publica a realizacao de concurso publico.', 'Cargos efetivos.']])
        self.retained_failure(pdf, 'lead_publication_date_conflict', detail=detail)

    def test_newer_preview_survives_late_unconfirmed_native_output(self):
        from app.ingestion_downloads import _archive_download
        from app.ingestion_storage import encode
        if not hasattr(self.repo, 'database_url'):
            self.skipTest('The competing failure-transaction test requires PostgreSQL read-committed isolation')
        bad = edition_pdf([['EDITAL N. 2, DE 04 DE SETEMBRO DE 2024',
            'A OUTRA INSTITUICAO, torna publica a realizacao de concurso publico.', 'Cargos efetivos.']])
        good = edition_pdf([['EDITAL N. 2, DE 04 DE SETEMBRO DE 2024',
            'A CEFET-MG, torna publica a realizacao de concurso publico.', 'Cargos efetivos.']])
        reached, release = Event(), Event()
        active = {'enabled': False, 'reads': 0}
        original = self.repo.connection

        @contextmanager
        def connections():
            with original() as db:
                yield PreviewConnection(db, active, reached, release)

        def activate():
            active['enabled'] = True

        with patch.object(self.repo, 'connection', connections), ThreadPoolExecutor(thread_name_prefix='native-race') as pool:
            worker = pool.submit(self.native_pipeline, bad, activate)
            try:
                self.assertTrue(reached.wait(15), 'The real native failure never reached its second transaction')
                with original() as db:
                    row = db.execute("SELECT * FROM ingestion_inspection_evidence WHERE state='fetched'").fetchone()
                    newer = json.loads(row['payload'])
                    newer['lead_pdf']['document'] = _archive_download(good, newer['lead_pdf']['document']['url'])
                    newer['newer_preview'] = True
                    db.execute('UPDATE ingestion_inspection_evidence SET payload=? WHERE source_id=? AND record_key=? AND record_revision=?',
                        (encode(newer), row['source_id'], row['record_key'], row['record_revision']))
            finally:
                release.set()
            outcome, evidence, _ = worker.result(timeout=15)
        self.assertEqual(outcome, 'superseded')
        self.assertEqual(evidence, newer)
        with original() as db:
            self.assertEqual(db.execute('SELECT state FROM ingestion_inspection_evidence').fetchone()[0], 'fetched')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)


class NativeRequalificationSqliteTest(NativeRequalificationAssertions, unittest.TestCase):
    repository = staticmethod(canary.CefetCanarySqliteTest.repository)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class NativeRequalificationPostgresTest(NativeRequalificationAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
