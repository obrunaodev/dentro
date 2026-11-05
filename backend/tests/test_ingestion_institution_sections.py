"""Observed accordion acquisition retains one archive without claiming legal editions."""
import base64
import gzip
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.ingestion_institution_sections import acquire_institution_sections
from app.ingestion_institution_listing import InstitutionNamespaceViolation
from collectors.institution_sections import parse_sections_listing

URL = 'https://public.example.org/concursos'


def entry(url=URL):
    return {'id': 'public-source', 'kind': 'institution', 'url': url, 'label': 'Instituição pública',
            'jurisdiction': 'federal', 'branch': 'executive',
            'geography': {'jurisdiction': 'federal', 'state': None, 'municipality_id': None},
            'authority_status': 'pending'}


def group(key='one', label='Analista'):
    return ('<div class="card"><div class="card-header" id="head_' + key + '">'
            '<button aria-controls="panel_' + key + '" data-target="#panel_' + key + '">'
            '<span class="text">' + label + '</span></button></div>'
            '<div class="collapse" id="panel_' + key + '" aria-labelledby="head_' + key + '">'
            '<a href="opening.pdf">Edital de abertura</a></div></div>')


def page(content):
    return ('<div class="main"><h1>Concursos públicos</h1>' + content + '</div>').encode()


class InstitutionSectionsAcquisitionTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.environment = patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': self.temp.name})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def captured(self):
        artifact = json.loads((Path(__file__).resolve().parents[2]
            / 'tests/fixtures/collectors/institution_sections_rendered.json').read_text())
        body = gzip.decompress(base64.b64decode(artifact['body']))
        self.assertEqual(hashlib.sha256(body).hexdigest(), artifact['sha256'])
        return artifact, body

    def acquire(self, body, url=URL):
        source, result = entry(url), {}
        success = acquire_institution_sections(source, body, {}, result)
        return success, source, result

    def test_original_page_acquires_nine_interface_groups_without_editions_or_completion(self):
        artifact, body = self.captured()
        success, source, result = self.acquire(body, artifact['requested_url'])
        self.assertTrue(success, result)
        self.assertEqual(source['authority_status'], 'pending')
        definition = source['proposed_definition']
        from collectors.registry import validate_source
        self.assertEqual(validate_source(definition), definition)
        records, metadata = parse_sections_listing(body, {**definition, 'id': source['id']}, artifact['requested_url'])
        self.assertEqual(len(records), 9)
        self.assertEqual(result['sections_acquisition']['observed_sections'], 9)
        self.assertFalse(result['listing_receipt']['complete'])
        self.assertFalse(result['document_extraction_verified'])
        self.assertIsNone(metadata['section_receipt']['expected_edition_count'])
        self.assertTrue(all(row['institution'] is None and row['published_at'] is None for row in records))
        receipt = result['listing_receipt']['pages'][0]
        self.assertEqual(receipt['sha256'], artifact['sha256'])
        self.assertEqual((Path(self.temp.name) / receipt['archive_key']).read_bytes(), body)
        self.assertEqual(len(list((Path(self.temp.name) / 'validation_pages').iterdir())), 1)

    def test_generated_ids_keep_same_recipe_and_semantic_record_keys(self):
        body = page('<h4>2024</h4>' + group())
        rotated = body.replace(b'head_one', b'head_rotated').replace(b'panel_one', b'panel_rotated')
        records = []
        recipes = []
        for value in (body, rotated):
            success, source, result = self.acquire(value)
            self.assertTrue(success, result)
            recipes.append(source['proposed_definition']['config'])
            rows, _ = parse_sections_listing(value, {**source['proposed_definition'], 'id': source['id']}, URL)
            records.append([row['record_key'] for row in rows])
        self.assertEqual(recipes[0], recipes[1])
        self.assertEqual(records[0], records[1])

    def test_duplicate_paths_targets_and_nested_panels_do_not_acquire(self):
        fixtures = [page(group() + group('two')), page(group() + group()),
                    page(group().replace('<a href="opening.pdf">Edital de abertura</a>', group('inner', 'Técnico'))),
                    page(group()) + b'<footer><div id="panel_one">outside</div></footer>']
        for body in fixtures:
            with self.subTest(body=body):
                success, source, result = self.acquire(body)
                self.assertFalse(success)
                self.assertEqual(result['sections_acquisition']['state'], 'unsupported')
                self.assertNotIn('proposed_definition', source)

    def test_authorization_heading_inside_panel_is_not_another_discovery_group(self):
        content = group().replace('<a href="opening.pdf">', '<h2>Concurso autorizado</h2><a href="opening.pdf">')
        success, _, result = self.acquire(page(content))
        self.assertTrue(success, result)
        self.assertEqual(result['sections_acquisition']['observed_sections'], 1)

    def test_recipe_is_not_bound_to_institution_name_domain_or_year(self):
        success, source, result = self.acquire(page('<h4>2021</h4>' + group()), 'https://other.example.net/jobs')
        self.assertTrue(success, result)
        self.assertEqual(source['proposed_definition']['allowed_hosts'], ['other.example.net'])
        self.assertFalse(result['listing_receipt']['complete'])

    def test_foreign_observed_origin_is_not_approved(self):
        class Response(bytes):
            pass
        body = Response(page(group()))
        body.http_evidence = {'url': URL, 'final_url': 'https://foreign.example.net/concursos'}
        with self.assertRaises(InstitutionNamespaceViolation):
            self.acquire(body)

    def test_missing_entry_fields_reject_at_boundary(self):
        for value in ({'kind': 'institution'}, {**entry(), 'url': None}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                acquire_institution_sections(value, page(group()), {}, {})
        for body in (b'', b'x' * (5 * 1024 * 1024 + 1)):
            with self.subTest(bytes=len(body)), self.assertRaises(ValueError):
                acquire_institution_sections(entry(), body, {}, {})


class InstitutionSectionsInspectionGateTest(unittest.TestCase):
    from test_ingestion_contracts import IngestionContractsTest as Contracts
    setUp = Contracts.setUp
    repository = Contracts.repository
    from test_ingestion_admission import AdmissionAssertions
    prepare = AdmissionAssertions.prepare

    def test_qualified_recipe_uses_original_archive_without_whole_root_fetch(self):
        from app.ingestion_registry import validate_reader_result
        from app.ingestion_listing import request_listing
        from app.ingestion_storage import transaction
        from app.worker import process_job
        self.prepare()
        with self.repo.connection() as db:
            workspace_count = db.execute('SELECT count(*) FROM contest_workspaces').fetchone()[0]
        current = self.registry.get(self.source)
        body = page('<h4>2024</h4>' + group())
        proposed, acquisition = {**current, 'label': current['definition']['label']}, {}
        self.assertTrue(acquire_institution_sections(proposed, body, {}, acquisition), acquisition)
        current['definition'] = proposed['proposed_definition']
        self.registry.revise(current, current['revision'], 'isolated sections boundary fixture')
        current = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, current, acquisition)
        request_listing(self.repo, self.source, {**current['definition'], 'registry_id': self.source})
        with patch('collectors.sources.fetch', return_value=body):
            listing = self.queue.claim(['ingestion_listing'])
            process_job(self.repo, self.queue, listing, '/unused/catalog.json')
        admission = self.queue.claim(['ingestion_admission'])
        self.assertIsNotNone(admission)
        self.assertEqual(process_job(self.repo, self.queue, admission, '/unused/catalog.json'), 'waiting_inspection')
        with patch('app.ingestion_inspection.fetch', side_effect=AssertionError('must not fetch whole root')):
            job = self.queue.claim(['ingestion_inspection'])
            self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'awaiting_inspection_cpu')
            cpu = self.queue.claim(['ingestion_inspection_cpu'])
            self.assertEqual(process_job(self.repo, self.queue, cpu, '/unused/catalog.json'), 'inspection_incomplete')
        with self.repo.connection() as db:
            row = db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()
            self.assertEqual(json.loads(row['payload'])['reason'], 'unique_opening_pdf_link_unconfirmed')
            self.assertEqual(db.execute('SELECT count(*) FROM contest_workspaces').fetchone()[0], workspace_count)
