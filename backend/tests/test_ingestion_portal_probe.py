import hashlib
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from app.ingestion_admission import admit_record
from app.ingestion_authority import approve_directory_record, publisher_scope
from app.ingestion_candidate_jobs import admit_candidate
from app.ingestion_discovery import retain_record
from app.ingestion_downloads import download_owned_resource
from app.ingestion_directory_jobs import run_issuer_directory
from app.ingestion_issuer_followup import follow_gazette_issuer
from app.ingestion_registry import validate_reader_result
from app.ingestion_resource_handoffs import materialize_resource
from app.ingestion_storage import transaction
from app.source_registry import SourceRegistry
from app.source_validation import validate_candidate
from collectors.protocols import parse_json
from collectors.registry import validate_source
from collectors.sources import archive_response
from test_ingestion_admission import AdmissionAssertions
import test_ingestion_contracts as contracts


class PortalProbeAssertions:
    def test_unknown_issuer_schedules_and_replays_real_directory_without_user_url(self):
        from app.bootstrap_discovery import initialize_discovery
        AdmissionAssertions.prepare(self)
        entry = self.registry.get(self.source)
        entry['kind'], entry['url'] = 'gazette', 'https://www.in.gov.br/'
        entry['jurisdiction'] = 'federal'
        entry['geography'] = {'jurisdiction': 'federal', 'state': None, 'municipality_id': None}
        entry['definition'].update(url=entry['url'], allowed_hosts=['www.in.gov.br'], path_prefix='/', role='gazette',
                                   jurisdiction='federal', geography=entry['geography'])
        entry['definition']['config']['record_mapping']['kind'] = 'publication'
        entry['definition']['config']['document'] = {'isolated': True, 'html_class': 'texto-dou'}
        entry['authority_review'].update(verified_scope=publisher_scope(entry), verified_namespace=entry['url'], evidence_url=entry['url'])
        self.registry.revise(entry, entry['revision'], 'fixture gazette')
        self.entry = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        initialize_discovery(self.repo, Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json')
        fixtures = Path(__file__).parent / 'fixtures'
        original = json.loads((fixtures / 'ifmg-2026-dou-observation.json').read_text())
        record, = AdmissionAssertions.retain(self, {'id': 'ifmg-1077', **original})
        self.assertEqual(admit_candidate(self.repo, AdmissionAssertions.job(self, record)).outcome, 'admitted')
        with self.repo.connection() as db:
            workspace = json.loads(db.execute("SELECT payload FROM contest_workspaces WHERE id<>'workspace'").fetchone()[0])
        selected = {self.source: {'research_context': {'states': [{'name': 'Minas Gerais'}]}}}
        follow_gazette_issuer(self.repo, workspace, selected)
        follow_gazette_issuer(self.repo, workspace, selected)
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead',updated_at=0 WHERE kind='ingestion_issuer_directory'")
        follow_gazette_issuer(self.repo, workspace, selected)
        job = self.queue.claim(['ingestion_issuer_directory'])
        self.assertIsNotNone(job)
        config = self.registry.dataset('discovery_policy.json')['independent_issuer_directory']
        api = config['api_root']
        region = '/entidades-custodiadoras-no-estado-de-minas-gerais'
        detail = region + '/instituto-federal-de-educacao-ciencia-e-tecnologia-de-minas-gerais'
        pages = {api + '?b_size=100': (fixtures / 'conarq-2026-root.json').read_bytes(),
                 api + region + '?b_start=0&b_size=100': (fixtures / 'conarq-2026-state-all.json').read_bytes(),
                 api + detail: (fixtures / 'conarq-2026-ifmg-detail.json').read_bytes(),
                 'https://www.ifmg.edu.br/portal': (fixtures / 'ifmg-2026-official-home.html').read_bytes()}
        with patch('app.ingestion_directory_jobs.fetch', side_effect=lambda url, **kwargs: pages[url]):
            self.assertEqual(run_issuer_directory(self.repo, job).outcome, 'issuer_directory_matched')
        with self.repo.connection() as db:
            rows = db.execute('SELECT state,payload FROM ingestion_issuer_directory_searches').fetchall()
        self.assertEqual(len(rows), 1)
        result = json.loads(rows[0]['payload'])
        self.assertEqual(result['results'][0]['proof']['parent'], 'Ministério da Educação')
        self.assertEqual(result['results'][0]['proof']['directory_items'], 72)
        with self.repo.connection() as db:
            status = json.loads(db.execute('SELECT payload FROM ingestion_issuer_followups').fetchone()[0])
        from app.ingestion_authority import authority_current
        verified = status['independent_directory']['verified_registry_id']
        self.assertIsNotNone(verified)
        self.assertTrue(authority_current(self.repo, verified))
        self.assertIsNone(self.queue.claim(['ingestion_issuer_directory']))
        with patch.dict(os.environ, {'DENTRO_DOWNLOAD_RESERVE_BYTES': '0'}), \
                patch('app.ingestion_downloads.fetch', return_value=(fixtures / 'ifmg-2026-dou-opening.html').read_bytes()), \
                patch('app.ingestion_downloads.reserve_publisher'):
            download_owned_resource(self.repo, self.queue.claim(['ingestion_fetch']))
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        from app.ingestion_issuer_refresh import dispatch_issuer_refreshes
        self.assertEqual(len(dispatch_issuer_refreshes(self.repo, {self.source}, selected=selected)), 1)
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'admitted')
        with self.repo.connection() as db:
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (workspace['id'],)).fetchone()[0])
        follow_gazette_issuer(self.repo, workspace, selected)
        with self.repo.connection() as db:
            followup = json.loads(db.execute('SELECT payload FROM ingestion_issuer_followups').fetchone()[0])
        lead, = followup['literal_site_leads']
        root = lead['url']
        portal = {root: (fixtures / 'ifmg-2026-portal-root.html').read_bytes(),
                  root + 'edital': (fixtures / 'ifmg-2026-official-directory.html').read_bytes(),
                  root + 'edital/ver/168': (fixtures / 'ifmg-2026-official-contest.html').read_bytes()}
        self.queue.enqueue('source_validation', 'probe:' + lead['source_id'], {'source_id': lead['source_id']})
        with patch('app.source_validation.fetch', side_effect=lambda url, **kwargs: portal[url]), patch('time.sleep'):
            validate_candidate(self.repo, lead['source_id'], self.queue.claim(['source_validation']))
        candidate = self.registry.get(lead['source_id'])
        self.assertEqual(candidate['authority_status'], 'approved')
        self.assertEqual(candidate['portal_edition_evidence']['match']['notice_id'], '1077/2026')
        self.assertTrue(authority_current(self.repo, candidate['id']))
        from app.ingestion_issuer_links import _queue_lead
        from app.ingestion_employers import resolve_employer
        with transaction(self.repo) as db:
            article_row = db.execute('SELECT payload FROM discovery_records WHERE source_id=? AND record_key=?',
                                     (self.source, record['record_key'])).fetchone()
            article = json.loads(article_row['payload'])
            employer = resolve_employer(db, self.entry, article)
            grant = db.execute('SELECT * FROM ingestion_resource_grants WHERE source_id=? AND record_key=?',
                               (self.source, record['record_key'])).fetchone()
            version = db.execute('SELECT digest,archive_key FROM resource_versions WHERE resource_key=? ORDER BY revision DESC LIMIT 1',
                                 (grant['resource_key'],)).fetchone()
            other = {**article, 'title': 'EDITAL Nº 1078, DE 6 DE OUTUBRO DE 2026'}
            conflict = _queue_lead(db, self.repo, {'source_id': self.source, 'record_revision': 1, 'record': other},
                                   employer, version, grant['id'], root, 'fixture', None)
        self.assertEqual(conflict['authority'], 'different_edition_requires_separate_channel')
        self.assertTrue(authority_current(self.repo, candidate['id']))
        from app.ingestion_listing import enumerate_listing, request_listing
        from app.ingestion_source_owner import source_owner
        definition = {**candidate['definition'], 'registry_id': candidate['id']}
        self.assertEqual(source_owner(self.repo, candidate['id'], definition), 'v2')
        request_listing(self.repo, candidate['id'], definition)
        with patch('collectors.sources.fetch', return_value=portal[root + 'edital']):
            enumerate_listing(self.repo, self.queue.claim(['ingestion_listing']))
        with self.repo.connection() as db:
            records = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM discovery_records WHERE source_id=?', (candidate['id'],))]
        self.assertEqual(len(records), 1)
        match = next(item for item in records if '1077/2026' in item['title'])
        key = 'admission:' + candidate['id'] + ':' + match['record_key']
        queued = self.queue.get(key)
        self.queue.promote(key, queued['payload'])
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'admitted')
        with self.repo.connection() as db:
            linked = db.execute('SELECT workspace_id FROM discovery_records WHERE source_id=? AND record_key=?',
                                (candidate['id'], match['record_key'])).fetchone()[0]
        self.assertEqual(linked, workspace['id'])
        archived_detail = result['results'][0]['archives']['detail']['archive_key']
        Path(os.environ['DENTRO_SOURCE_ARCHIVE'], archived_detail).write_bytes(b'tampered')
        self.assertFalse(authority_current(self.repo, verified))
        self.assertFalse(authority_current(self.repo, candidate['id']))

    def prepare_directory_employer(self, name):
        directory_url = 'https://directory.example.org/'
        definition = {'url': directory_url, 'label': 'Official directory', 'adapter': 'json', 'role': 'institution',
            'jurisdiction': 'state', 'branch': 'executive',
            'geography': {'jurisdiction': 'state', 'state': 'AA', 'municipality_id': None},
            'config': {'items_path': 'items', 'authority_directory': True,
                'record_mapping': {'id_path': 'id', 'kind': 'unresolved', 'end_path': 'end'},
                'fields': {key: key for key in ('title', 'url', 'institution', 'institution_id',
                    'jurisdiction', 'branch', 'state', 'municipality_id', 'publisher_role')}}}
        parent = {'id': 'directory-parent', 'url': directory_url, 'label': 'Official directory', 'kind': 'institution',
                  'jurisdiction': 'state', 'branch': 'executive', 'geography': definition['geography'],
                  'provenance_url': directory_url, 'definition': None, 'status': 'discovered'}
        self.registry.discover(parent)
        parent = self.registry.get(parent['id'])
        parent.update(definition=definition, authority_status='approved')
        parent['authority_review'] = {'reviewer_id': 1, 'evidence_url': directory_url,
            'verified_namespace': directory_url, 'verified_scope': publisher_scope(parent), 'verified_institution': 'Official Directory'}
        self.registry.revise(parent, parent['revision'], 'fixture directory authority')
        parent = self.registry.get(parent['id'])
        candidate = {**parent, 'id': 'directory-employer', 'url': 'https://www.ifmg.edu.br/portal',
                     'label': name, 'definition': None, 'authority_status': 'pending'}
        self.registry.discover(candidate)
        candidate = self.registry.get(candidate['id'])
        item = {'id': 'official-native', 'title': name, 'institution': name, 'institution_id': 'native-issuer',
                'url': candidate['url'], 'jurisdiction': 'state', 'branch': 'executive', 'state': 'AA',
                'municipality_id': None, 'publisher_role': 'institution'}
        body = json.dumps({'items': [item], 'end': True}).encode()
        digest = hashlib.sha256(body).hexdigest()
        archive = archive_response('independent_directory_fixture', body, digest)
        record, = parse_json(body, validate_source(definition), directory_url)[0]
        record['listing_evidence'] = {'url': directory_url, 'sha256': digest, 'archive_key': archive}
        with transaction(self.repo) as db:
            retain_record(db, 'directory-records', record)
        result = approve_directory_record(self.repo, candidate['id'], candidate['revision'], parent['id'],
                                          'directory-records', record['record_key'], 'fixture-directory')
        self.assertEqual(result['state'], 'approved')

    def test_archive_to_independent_directory_to_real_portal_match(self):
        AdmissionAssertions.prepare(self)
        entry = self.registry.get(self.source)
        entry['kind'], entry['url'] = 'gazette', 'https://www.in.gov.br/'
        entry['definition'].update(url=entry['url'], allowed_hosts=['www.in.gov.br'], path_prefix='/', role='gazette')
        entry['definition']['config']['record_mapping']['kind'] = 'publication'
        entry['definition']['config']['document'] = {'isolated': True, 'html_class': 'texto-dou'}
        entry['authority_review'].update(verified_scope=publisher_scope(entry), verified_namespace=entry['url'], evidence_url=entry['url'])
        self.registry.revise(entry, entry['revision'], 'fixture gazette')
        self.entry = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        legal = 'Instituto Federal de Educação Ciência e Tecnologia de Minas Gerais'
        self.prepare_directory_employer(legal)
        fixtures = Path(__file__).parent / 'fixtures'
        original = json.loads((fixtures / 'ifmg-2026-dou-observation.json').read_text())
        record, = AdmissionAssertions.retain(self, {'id': 'ifmg-1077', **original})
        self.assertEqual(admit_candidate(self.repo, AdmissionAssertions.job(self, record)).outcome, 'admitted')
        with self.repo.connection() as db:
            workspace = json.loads(db.execute("SELECT payload FROM contest_workspaces WHERE id<>'workspace'").fetchone()[0])
        with patch.dict(os.environ, {'DENTRO_DOWNLOAD_RESERVE_BYTES': '0'}), \
                patch('app.ingestion_downloads.fetch', return_value=(fixtures / 'ifmg-2026-dou-opening.html').read_bytes()), \
                patch('app.ingestion_downloads.reserve_publisher'):
            download_owned_resource(self.repo, self.queue.claim(['ingestion_fetch']))
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        follow_gazette_issuer(self.repo, workspace, {})
        with self.repo.connection() as db:
            followup = json.loads(db.execute('SELECT payload FROM ingestion_issuer_followups').fetchone()[0])
        lead, = followup['literal_site_leads']
        candidate = self.registry.get(lead['source_id'])
        self.assertEqual(candidate['label'], 'instituto federal de minas gerais')
        from app.bootstrap_discovery import initialize_discovery
        initialize_discovery(self.repo, Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json')
        root = 'https://portal.concursos.ifmg.edu.br/'
        pages = {root: (fixtures / 'ifmg-2026-portal-root.html').read_bytes(),
                 root + 'edital': (fixtures / 'ifmg-2026-official-directory.html').read_bytes(),
                 root + 'edital/ver/168': (fixtures / 'ifmg-2026-official-contest.html').read_bytes()}
        self.queue.enqueue('source_validation', 'probe:' + candidate['id'], {'source_id': candidate['id']})
        job = self.queue.claim(['source_validation'])
        with patch('app.source_validation.fetch', side_effect=lambda url, **kwargs: pages[url]), \
                patch('time.sleep'):
            validate_candidate(self.repo, candidate['id'], job)
        stored = self.registry.get(candidate['id'])
        self.assertEqual(stored['portal_edition_evidence']['state'], 'matched', stored.get('portal_edition_evidence'))
        self.assertEqual(stored['portal_edition_evidence']['match']['notice_id'], '1077/2026')
        self.assertEqual(stored['portal_edition_evidence']['match']['detail_url'], root + 'edital/ver/168')
        self.assertEqual(stored['authority_status'], 'approved')
        from app.ingestion_authority import authority_current
        self.assertTrue(authority_current(self.repo, candidate['id']))
        from app.ingestion_listing import enumerate_listing, request_listing
        from app.ingestion_source_owner import source_owner
        definition = {**stored['definition'], 'registry_id': candidate['id']}
        self.assertEqual(source_owner(self.repo, candidate['id'], definition), 'v2')
        request_listing(self.repo, candidate['id'], definition)
        with patch('collectors.sources.fetch', return_value=pages[root + 'edital']):
            enumerate_listing(self.repo, self.queue.claim(['ingestion_listing']))
        with self.repo.connection() as db:
            rows = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM discovery_records WHERE source_id=?', (candidate['id'],))]
        matching = next(row for row in rows if '1077/2026' in row['title'])
        self.assertEqual(len(rows), 1)
        key = 'admission:' + candidate['id'] + ':' + matching['record_key']
        queued = self.queue.get(key)
        self.queue.promote(key, queued['payload'])
        job = self.queue.claim(['ingestion_admission'])
        self.assertEqual(job['job_key'], key)
        self.assertEqual(admit_candidate(self.repo, job).outcome, 'admitted')
        with self.repo.connection() as db:
            linked = db.execute('SELECT workspace_id FROM discovery_records WHERE source_id=? AND record_key=?',
                                (candidate['id'], matching['record_key'])).fetchone()[0]
            links = db.execute('SELECT COUNT(*) FROM workspace_record_links WHERE workspace_id=?', (workspace['id'],)).fetchone()[0]
        self.assertEqual(linked, workspace['id'])
        self.assertEqual(links, 2)


class PortalProbeSqliteTest(PortalProbeAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class PortalProbePostgresTest(PortalProbeAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
