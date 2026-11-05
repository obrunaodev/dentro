"""Reproducible archived queue/native replay; this is not a legacy crawler benchmark."""
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import tempfile
import time
import unittest

from app.ingestion_pdf import native_batch
from app.ingestion_resources import record_version
from app.ingestion_work import begin_association, complete_association, request_association
import test_ingestion_contracts as contracts
from test_ingestion_gazette import edition_pdf
import test_ingestion_admission as admission
import test_ingestion_container as container
import test_ingestion_inspection as inspection_tests


def cpu_seconds():
    """Include CPU consumed by the bounded native-extraction subprocess."""
    current = resource.getrusage(resource.RUSAGE_SELF)
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    return current.ru_utime + current.ru_stime + children.ru_utime + children.ru_stime


class ArchivedReplayAssertions:
    def archived_replay(self, files, eager):
        start, cpu = time.monotonic(), cpu_seconds()
        metrics = {'network_requests': 0, 'network_bytes': 0, 'archive_observations': 0,
                   'archive_bytes': 0, 'native_extractions': 0, 'reconciliations': 0}
        paths = [{'parent_url': f'https://publisher.example.org/path/{number}'} for number in range(10000)]
        candidates = set()
        self.archived_paths = {hashlib.sha256(path.read_bytes()).hexdigest(): path for path in files}
        for index, path in enumerate(files):
            body = path.read_bytes()
            digest = hashlib.sha256(body).hexdigest()
            record_version(self.repo, self.resource, {'sha256': digest, 'archive_key': 'fixture/' + digest,
                'media_type': 'application/pdf', 'url': 'https://publisher.example.org/edital.pdf'})
            association = request_association(self.repo, 'workspace', self.resource, 'whole', self.context,
                paths if index == 0 else paths[:1], 'source')
            metrics['archive_observations'] += 1
            metrics['archive_bytes'] += len(body)
            if eager:
                candidates.update(self.reconcile_native(metrics))
        if not eager:
            candidates.update(self.reconcile_native(metrics))
        with self.repo.connection() as db:
            current = db.execute('SELECT * FROM contest_resources WHERE id=?', (association,)).fetchone()
            provenance = db.execute('SELECT COUNT(*) FROM resource_provenance').fetchone()[0]
            jobs = db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_reconcile'").fetchone()[0]
            associations = db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0]
            revisions = db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0]
        self.assertEqual(current['desired_generation'], 100)
        self.assertEqual(current['applied_generation'], 100)
        self.assertEqual(provenance, 10000)
        self.assertEqual(jobs, 1)
        self.assertEqual(associations, 1)
        self.assertEqual(revisions, 100)
        self.assertIsNone(self.queue.claim(['ingestion_reconcile']))
        expected = {'01/2026'}
        self.assertEqual(candidates, expected)
        return {**metrics, 'provenance_edges': provenance, 'association_rows': associations, 'retained_raw_revisions': revisions,
            'queue_rows': jobs, 'fixture_candidate_recall': len(candidates & expected) / len(expected),
            'fixture_candidate_ids': sorted(candidates), 'cpu_seconds': cpu_seconds() - cpu,
            'wall_seconds': time.monotonic() - start}

    def reconcile_native(self, metrics):
        job = self.queue.claim(['ingestion_reconcile'])
        self.assertIsNotNone(job)
        execution = begin_association(self.repo, job)
        digest = execution['input']['document']['sha256']
        path = self.archived_paths[digest]
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)
        result = native_batch(str(path), count=1, timeout=30)
        self.assertTrue(result['complete'])
        self.assertEqual(len(result['pages']), 1)
        ids = sorted(set(re.findall(r'Edital (\d+/\d{4})', result['pages'][0]['text'])))
        complete_association(self.repo, job, execution['id'], {'fixture_candidate_ids': ids})
        metrics['native_extractions'] += 1
        metrics['reconciliations'] += 1
        return ids

    def test_same_archive_eager_and_coalesced_replay(self):
        with tempfile.TemporaryDirectory() as folder:
            files = []
            for index in range(100):
                path = Path(folder) / f'revision-{index:03d}.pdf'
                path.write_bytes(edition_pdf([['Concurso publico. Edital 01/2026.',
                    'Instituto Publico. Cargo: Analista de Tecnologia da Informacao.',
                    'Regime estatutario. Lotacao: Estado de Minas Gerais.',
                    'Publicacao oficial com requisitos, vagas e remuneracao.', f'Revisao documental {index}.']]))
                files.append(path)
            input_digest = hashlib.sha256(b''.join(path.read_bytes() for path in files)).hexdigest()
            reports = {}
            for eager in (True, False):
                self.setUp()
                reports['eager_current_engine' if eager else 'coalesced_current_engine'] = self.archived_replay(files, eager)
        self.assertEqual(reports['eager_current_engine']['native_extractions'], 100)
        self.assertEqual(reports['coalesced_current_engine']['native_extractions'], 1)
        self.assertEqual(reports['eager_current_engine']['archive_bytes'], reports['coalesced_current_engine']['archive_bytes'])
        receipt = {'benchmark': 'archived_queue_native_replay', 'archived_sequence_sha256': input_digest,
            'cpu_scope': 'Client process and native extraction children; excludes database server CPU.',
            'scope': 'Current-engine eager versus deferred reconciliation, not historical legacy. '
                     'Recall measures explicit fixture notice tokens, not full catalog publication. '
                     'Archive replay performs no network requests. Fixture creation is outside timings.',
            'reports': reports}
        print(json.dumps(receipt, sort_keys=True), flush=True)
        output = os.environ.get('DENTRO_BENCHMARK_RECEIPT')
        if output:
            Path(output).write_text(json.dumps(receipt, indent=2) + '\n')


class ArchivedReplaySqliteTest(ArchivedReplayAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ArchivedReplayPostgresTest(ArchivedReplayAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository


class IncrementalContainerReplaySqliteTest(unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository

    prepare = inspection_tests.InspectionAssertions.prepare
    record = inspection_tests.InspectionAssertions.record
    candidate = inspection_tests.InspectionAssertions.candidate
    run_inspection_fetch = inspection_tests.InspectionAssertions.run_inspection_fetch
    retain = admission.AdmissionAssertions.retain
    job = admission.AdmissionAssertions.job

    def test_new_link_after_raw_or_record_revision_needs_one_turn(self):
        from app.ingestion_container import request_container_inventory
        from app.ingestion_record_context import evidence_context
        from app.ingestion_storage import transaction
        from collectors.sources import archive_response
        links = ''.join(f'<a href="https://storage.example.org/{index}.pdf">Anexo {index}</a>' for index in range(32))
        container.ContainerAssertions.inspected(self, links)
        from app.ingestion_container import scan_container
        while True:
            job = self.queue.claim(['ingestion_container'])
            if job is None:
                break
            scan_container(self.repo, job)
        with self.repo.connection() as db:
            scan = dict(db.execute('SELECT * FROM ingestion_container_scans').fetchone())
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (scan['workspace_id'],)).fetchone()[0])
        links += '<a href="https://storage.example.org/new.pdf">Anexo novo</a>'
        for revision_change in (False, True):
            context = evidence_context(self.repo, self.source, scan['record_key'], scan['record_revision'])
            inspection = dict(context['inspection'])
            body = (f'<html><!-- changed raw wrapper {revision_change} --><main><h1>Concurso publico - Edital 01/2026</h1>{links}</main></html>').encode()
            digest = hashlib.sha256(body).hexdigest()
            inspection.update(sha256=digest, archive_key=archive_response('incremental_fixture', body, digest))
            if not revision_change:
                inspection['links'] = [*inspection['links'], {**inspection['links'][0],
                    'url': 'https://storage.example.org/new.pdf', 'literal': '/new.pdf', 'title': 'Anexo novo'}]
            revision = scan['record_revision'] + int(revision_change)
            with transaction(self.repo) as db:
                db.execute('UPDATE discovery_records SET revision=? WHERE source_id=? AND record_key=?',
                    (revision, self.source, scan['record_key']))
                db.execute('UPDATE ingestion_inspection_evidence SET record_revision=?,payload=? WHERE source_id=? AND record_key=?',
                    (revision, json.dumps(inspection), self.source, scan['record_key']))
            context = evidence_context(self.repo, self.source, scan['record_key'], revision)
            with transaction(self.repo) as db:
                from app.ingestion_routes import capture_routes
                fence = capture_routes(db, ['shared-resources', 'source:' + self.source], 'v2')
                request_container_inventory(db, self.repo, context, workspace, fence)
            turns = 0
            while True:
                job = self.queue.claim(['ingestion_container'])
                if job is None:
                    break
                from app.ingestion_container import scan_container
                scan_container(self.repo, job)
                turns += 1
            with self.repo.connection() as db:
                latest = db.execute('SELECT * FROM ingestion_container_scans WHERE record_revision=? AND digest=?', (revision, digest)).fetchone()
                self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_container_links WHERE scan_id=?', (latest['id'],)).fetchone()[0], 33)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 33)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_fetch'").fetchone()[0], 33)
                for grant in db.execute('SELECT record_revision,payload FROM ingestion_resource_grants').fetchall():
                    self.assertEqual(grant['record_revision'], revision)
                    self.assertEqual(json.loads(grant['payload'])['evidence']['inspection']['sha256'], digest)
            with self.subTest(record_revision_changed=revision_change):
                self.assertLessEqual(turns, 1, 'Unchanged contextual links must not consume repeated sixteen-link processing turns')


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class IncrementalContainerReplayPostgresTest(IncrementalContainerReplaySqliteTest):
    repository = contracts.IngestionPostgresTest.repository
