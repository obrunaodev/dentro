"""Idle completed containers are revisited once after qualification policy changes."""
import json
import hashlib
import os
import unittest
from unittest.mock import patch

from app.ingestion_container_refresh import dispatch_container_refreshes
from app.ingestion_routes import set_route
from test_ingestion_container_reuse import ContainerReuseAssertions
from test_ingestion_link_section_permissions import SectionPermissionAssertions
import test_ingestion_contracts as contracts


class ContainerRefreshAssertions:
    prepare = ContainerReuseAssertions.prepare
    record = ContainerReuseAssertions.record
    candidate = ContainerReuseAssertions.candidate
    run_inspection_fetch = ContainerReuseAssertions.run_inspection_fetch
    completed_container = ContainerReuseAssertions.completed_container
    drain = ContainerReuseAssertions.drain
    refresh = ContainerReuseAssertions.refresh
    retain = ContainerReuseAssertions.retain
    job = ContainerReuseAssertions.job
    materialized = SectionPermissionAssertions.materialized
    obsolete_faq = SectionPermissionAssertions.obsolete_faq

    def prior_policy(self):
        # Represent a persisted completed scan from the previous qualification policy.
        with self.repo.connection() as db:
            db.execute("UPDATE ingestion_container_scans SET state='complete'")
            db.execute("UPDATE worker_jobs SET state='succeeded' WHERE kind='ingestion_container'")
            return db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?',
                              (self.initial['workspace_id'],)).fetchone()[0]

    def test_completed_idle_scan_is_rescheduled_once_and_dead_current_work_stays_dead(self):
        with patch('app.ingestion_container_reuse.POLICY', 1):
            self.completed_container(1)
        generation = self.prior_policy()
        self.assertEqual(dispatch_container_refreshes(self.repo, {'unselected'}), [])
        self.assertEqual(len(dispatch_container_refreshes(self.repo, {self.source}, limit=1)), 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_container_scans').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?',
                                       (self.initial['workspace_id'],)).fetchone()[0], generation + 1)
            db.execute("UPDATE worker_jobs SET state='dead',attempts=max_attempts WHERE kind='ingestion_container' AND state='queued'")
        self.assertEqual(dispatch_container_refreshes(self.repo, {self.source}, limit=1), [])
        self.assertEqual(dispatch_container_refreshes(self.repo, {self.source}, limit=1), [])
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_container' AND state='dead'").fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?',
                                       (self.initial['workspace_id'],)).fetchone()[0], generation + 1)

    def test_current_policy_is_stable_and_paused_route_cannot_create_refresh(self):
        self.completed_container(1)
        self.assertEqual(dispatch_container_refreshes(self.repo, {self.source}), [])
        self.prior_policy()
        with self.repo.connection() as db:
            epoch = db.execute('SELECT epoch FROM ingestion_routes WHERE id=?', ('source:' + self.source,)).fetchone()[0]
        set_route(self.repo, 'source:' + self.source, 'paused', epoch, {'reason': 'isolated paused fixture'})
        self.assertEqual(dispatch_container_refreshes(self.repo, {self.source}), [])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_container_scans').fetchone()[0], 1)

    def test_old_policy_exhausted_ready_scan_gets_one_new_policy_job(self):
        with patch('app.ingestion_container_reuse.POLICY', 1):
            self.completed_container(1)
        with self.repo.connection() as db:
            db.execute("UPDATE ingestion_container_scans SET state='ready'")
            db.execute("UPDATE worker_jobs SET state='dead',attempts=max_attempts WHERE kind='ingestion_container'")
        self.assertEqual(len(dispatch_container_refreshes(self.repo, {self.source})), 1)
        self.assertEqual(dispatch_container_refreshes(self.repo, {self.source}), [])
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_container' AND state='dead'").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_container' AND state='queued'").fetchone()[0], 1)

    def test_current_policy_exhausted_ready_scan_is_not_revived(self):
        self.completed_container(1)
        with self.repo.connection() as db:
            db.execute("UPDATE ingestion_container_scans SET state='ready'")
            db.execute("UPDATE worker_jobs SET state='dead',attempts=max_attempts WHERE kind='ingestion_container'")
        self.assertEqual(dispatch_container_refreshes(self.repo, {self.source}), [])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_container_scans').fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_container' AND state='dead' AND attempts=max_attempts").fetchone()[0], 1)

    def test_idle_policy_upgrade_retracts_obsolete_owned_facts_without_new_listing(self):
        from app.ingestion_extraction import reconcile_pdf
        from app.ingestion_facts import extract_page_facts
        from test_ingestion_projection import ProjectionAssertions
        with patch('app.ingestion_container_reuse.POLICY', 1):
            context = self.materialized(['Quadro de cargos e vagas', 'Cargo: Analista de informatica',
                'Regime estatutario.', 'Local de trabalho: AA.',
                'As inscricoes serao realizadas no periodo de 02/11/2026 a 20/11/2026.'])
            while (job := self.queue.claim(['ingestion_reconcile'])) is not None:
                reconcile_pdf(self.repo, job)
            while (job := self.queue.claim(['ingestion_facts'])) is not None:
                extract_page_facts(self.repo, job)
            self.assertEqual(ProjectionAssertions.project(self)['catalog_decision']['inclusion'], 'active')
            self.obsolete_faq(context)
            self.prior_policy()
        self.assertEqual(len(dispatch_container_refreshes(self.repo, {self.source})), 1)
        self.assertEqual(self.drain(), 1)
        retracted = ProjectionAssertions.project(self)
        self.assertEqual(retracted['catalog_decision']['inclusion'], 'preliminary')
        self.assertEqual(retracted['facts']['roles'], [])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants WHERE active=1').fetchone()[0], 0)
            self.assertGreater(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0], 0)
        self.assertEqual(dispatch_container_refreshes(self.repo, {self.source}), [])

    def test_global_scan_cursor_reaches_source_after_first_five_hundred_selections(self):
        from app.ingestion_container_reuse import container_signature
        from app.ingestion_routes import capture_routes
        from app.ingestion_storage import transaction
        with patch('app.ingestion_container_reuse.POLICY', 1):
            context = self.completed_container(1)
        self.prior_policy()
        alias = 'a000'
        set_route(self.repo, 'source:' + alias, 'v2', 0, {'reason': 'isolated current reader alias'})
        with transaction(self.repo) as db:
            channel = db.execute('SELECT channel_id FROM ingestion_channel_aliases WHERE source_id=?', (self.source,)).fetchone()[0]
            db.execute('INSERT INTO ingestion_channel_aliases VALUES (?,?)', (alias, channel))
            original = dict(db.execute('SELECT * FROM discovery_records WHERE source_id=?', (self.source,)).fetchone())
            original['source_id'] = alias
            columns = list(original)
            db.execute('INSERT INTO discovery_records(' + ','.join(columns) + ') VALUES (' + ','.join('?' for _ in columns) + ')',
                       tuple(original[key] for key in columns))
            inspection = dict(db.execute('SELECT * FROM ingestion_inspection_evidence WHERE source_id=?', (self.source,)).fetchone())
            inspection['source_id'] = alias
            columns = list(inspection)
            db.execute('INSERT INTO ingestion_inspection_evidence(' + ','.join(columns) + ') VALUES (' + ','.join('?' for _ in columns) + ')',
                       tuple(inspection[key] for key in columns))
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (self.initial['workspace_id'],)).fetchone()[0])
            signature = container_signature({**context, 'source_id': alias}, workspace)
            # These are current-policy completed forensic scans, not pending work.
            for number in range(100):
                scan = {**self.initial, 'id': f'000{number:03d}', 'source_id': alias}
                columns = list(scan)
                db.execute('INSERT INTO ingestion_container_scans(' + ','.join(columns) + ') VALUES (' + ','.join('?' for _ in columns) + ')',
                           tuple(scan[key] for key in columns))
                db.execute('INSERT INTO ingestion_container_contexts(scan_id,fingerprint,generation,prepared) VALUES (?,?,?,1)',
                           (scan['id'], signature, number + 1))
        selected = {f'a{number:03d}' for number in range(500)} | {self.source}
        self.assertEqual(dispatch_container_refreshes(self.repo, selected), [])
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='containers'").fetchone()[0], '000099')
        self.assertEqual(len(dispatch_container_refreshes(self.repo, selected)), 1)

    def test_corrupt_archive_is_retained_as_scoped_gap_while_healthy_record_progresses(self):
        from collectors.archive import read_public_archive
        from collectors.sources import archive_response
        from app.ingestion_container_reuse import container_signature
        from app.ingestion_account_status import account_ingestion_issues
        from app.ingestion_storage import identity, transaction
        with patch('app.ingestion_container_reuse.POLICY', 1):
            context = self.completed_container(1)
        self.prior_policy()
        path, body = read_public_archive(context['inspection']['archive_key'], context['inspection']['sha256'], 100000)
        healthy_body = body + b'<!-- independent healthy archived response -->'
        healthy_digest = hashlib.sha256(healthy_body).hexdigest()
        healthy_archive = archive_response('healthy_container', healthy_body, healthy_digest)
        alias = 'healthy-alias'
        set_route(self.repo, 'source:' + alias, 'v2', 0, {'reason': 'isolated healthy reader alias'})
        with transaction(self.repo) as db:
            channel = db.execute('SELECT channel_id FROM ingestion_channel_aliases WHERE source_id=?', (self.source,)).fetchone()[0]
            db.execute('INSERT INTO ingestion_channel_aliases VALUES (?,?)', (alias, channel))
            record = dict(db.execute('SELECT * FROM discovery_records WHERE source_id=?', (self.source,)).fetchone())
            record['source_id'] = alias
            columns = list(record)
            db.execute('INSERT INTO discovery_records(' + ','.join(columns) + ') VALUES (' + ','.join('?' for _ in columns) + ')',
                       tuple(record[key] for key in columns))
            inspection = dict(db.execute('SELECT * FROM ingestion_inspection_evidence WHERE source_id=?', (self.source,)).fetchone())
            payload = json.loads(inspection['payload'])
            from collectors.html_encoding import encoding_evidence
            from collectors.archive import read_public_archive
            payload.update(archive_key=healthy_archive, sha256=healthy_digest,
                           encoding_evidence=encoding_evidence(read_public_archive(healthy_archive, healthy_digest, 10485760)[1]))
            inspection.update(source_id=alias, payload=json.dumps(payload))
            columns = list(inspection)
            db.execute('INSERT INTO ingestion_inspection_evidence(' + ','.join(columns) + ') VALUES (' + ','.join('?' for _ in columns) + ')',
                       tuple(inspection[key] for key in columns))
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (self.initial['workspace_id'],)).fetchone()[0])
            with patch('app.ingestion_container_reuse.POLICY', 1):
                signature = container_signature({**context, 'source_id': alias, 'inspection': payload}, workspace)
            scan = {**self.initial, 'source_id': alias, 'digest': healthy_digest}
            scan['id'] = identity({'source': alias, 'record': context['record_key'], 'revision': context['record_revision'],
                                   'digest': payload['sha256'], 'context': signature})
            columns = list(scan)
            db.execute('INSERT INTO ingestion_container_scans(' + ','.join(columns) + ') VALUES (' + ','.join('?' for _ in columns) + ')',
                       tuple(scan[key] for key in columns))
            db.execute('INSERT INTO ingestion_container_contexts(scan_id,fingerprint,generation,prepared) VALUES (?,?,1,1)', (scan['id'], signature))
        path.write_bytes(b'corrupt temporary fixture bytes')
        self.assertEqual(len(dispatch_container_refreshes(self.repo, {self.source, alias})), 1)
        issues = account_ingestion_issues(self.repo, [{'id': self.source, 'label': 'Fixture'}])['container_refreshes']
        self.assertEqual(issues['total'], 1)
        self.assertEqual(issues['items'][0]['reason'], 'archive_missing_or_corrupt')
        self.assertEqual(issues['items'][0]['url'], context['record']['url'])
        self.assertNotIn(str(path), json.dumps(issues))
        self.assertEqual(account_ingestion_issues(self.repo, [])['container_refreshes'], {'total': 0, 'items': []})
        path.write_bytes(body)
        self.assertEqual(len(dispatch_container_refreshes(self.repo, {self.source, alias})), 1)
        self.assertEqual(account_ingestion_issues(self.repo, [{'id': self.source, 'label': 'Fixture'}])['container_refreshes']['total'], 0)

    def test_semantic_reparse_error_is_not_swallowed_as_missing_bytes(self):
        with patch('app.ingestion_container_reuse.POLICY', 1):
            self.completed_container(1)
        self.prior_policy()
        with self.repo.connection() as db:
            row = db.execute('SELECT payload FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()
            record = json.loads(row['payload'])
            record['title'] = 'Unarchived changed title'
            db.execute('UPDATE discovery_records SET payload=? WHERE source_id=?', (json.dumps(record), self.source))
        with self.assertRaisesRegex(ValueError, 'does not match archived evidence'):
            dispatch_container_refreshes(self.repo, {self.source})
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_container_refresh_gaps').fetchone()[0], 0)

    def test_refresh_limit_validates_at_public_boundary(self):
        for value in (0, 101, True, '1'):
            with self.subTest(limit=value), self.assertRaises(ValueError):
                dispatch_container_refreshes(self.repo, [], value)


class ContainerRefreshSqliteTest(ContainerRefreshAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ContainerRefreshPostgresTest(ContainerRefreshAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository

    def test_busy_pool_retries_refresh_without_blocking_dispatch(self):
        from concurrent.futures import ThreadPoolExecutor, TimeoutError
        from app.ingestion_storage import lock_admission_pool, transaction

        with patch('app.ingestion_container_reuse.POLICY', 1):
            self.completed_container(1)
        self.prior_policy()
        timed_out = False
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction(self.repo) as db:
                lock_admission_pool(db)
                running = pool.submit(dispatch_container_refreshes, self.repo, {self.source}, 1)
                try:
                    deferred = running.result(timeout=3)
                except TimeoutError:
                    timed_out = True
            if timed_out:
                running.result(timeout=10)
        self.assertFalse(timed_out, 'Refresh waited on the pool while holding source locks')
        self.assertEqual(deferred, [])
        self.assertEqual(len(dispatch_container_refreshes(self.repo, {self.source}, limit=1)), 1)
