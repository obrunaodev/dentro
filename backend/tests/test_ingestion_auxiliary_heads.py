"""Exercise opt-in auxiliary heads and actual parent revocation, before shared dispatch wiring."""
import base64
import copy
import hashlib
import json
import os
import unittest

from app.ingestion_authority import _authority_fingerprint
from app.ingestion_auxiliary_heads import auxiliary_fingerprint, auxiliary_reference, require_auxiliary_head, retain_auxiliary_head
from app.ingestion_routes import RouteChanged
from app.ingestion_registry import reader_status
from app.ingestion_storage import encode
from app.source_registry import SourceRegistry
from collectors.auxiliary_event_records import captured_event_record
from collectors.browser_client import RenderedBody, capture_fingerprint
from collectors.http_cache import _ResponseBody
import test_ingestion_auxiliary_api as auxiliary
import test_ingestion_contracts as contracts


def http(body, url, content_type):
    return _ResponseBody(body, {'url': url, 'final_url': url, 'status': 200, 'checked_at': 1,
                               'sha256': hashlib.sha256(body).hexdigest(), 'content_type': content_type})


def fixture_args(entry):
    url = entry['url']
    route = url.rstrip('/').split('/')[-1]
    script_url = url.rsplit('/', 1)[0] + '/app.js'
    endpoint = 'https://api.example.org/events/' + route
    page = http(('<html><script src="' + script_url + '"></script></html>').encode(), url, 'text/html; charset=utf-8')
    script = http(b'const endpoint="https://api.example.org/events";', script_url, 'application/javascript')
    authority = entry['authority_evidence']
    descriptor = {'version': 1, 'canonical_page_url': url, 'endpoint_url': endpoint, 'route_key': route,
        'event_key': route, 'event_key_comparison': 'exact', 'event_key_pointer': '/event', 'title_pointer': '/title',
        'publications_pointer': '/files', 'publication_fields': {'title': '/title', 'file_literal': '/name', 'date_literal': '/date'},
        'page_sha256': hashlib.sha256(page).hexdigest(), 'script': {'url': script_url,
        'sha256': hashlib.sha256(script).hexdigest(), 'endpoint_literal': 'https://api.example.org/events'},
        'parent': {'registry_id': entry['id'], 'authority_fingerprint': _authority_fingerprint(entry),
            'organizer_link_id': authority['organizer_link_id'], 'organizer_link_fingerprint': authority['organizer_link_fingerprint']}}
    raw = json.dumps({'event': route, 'title': 'Concurso público', 'files': [
        {'title': 'Edital de abertura', 'name': 'opening.pdf', 'date': 'literal unknown date'}]}).encode()
    spec = {'event_url': endpoint, 'script_url': script_url, 'script_sha256': hashlib.sha256(script).hexdigest()}
    permission = {'roots': [], 'exact': [url, endpoint, script_url]}
    common = {'status': 200, 'method': 'GET', 'checked_at': 1}
    report = {'fingerprint': capture_fingerprint(url, permission, spec),
        'event': {**common, 'request_url': endpoint, 'final_url': endpoint, 'resource_type': 'xhr', 'sha256': hashlib.sha256(raw).hexdigest(),
                  'bytes': len(raw), 'body_base64': base64.b64encode(raw).decode(), 'content_type': 'application/json'},
        'script': {**common, 'request_url': script_url, 'final_url': script_url, 'resource_type': 'script', 'sha256': hashlib.sha256(script).hexdigest(),
                   'bytes': len(script), 'content_type': 'application/javascript'}}
    body = b'<html><a href="/docs/opening.pdf">Edital de abertura</a></html>'
    dom = RenderedBody(body, {'url': url, 'representation': 'rendered_utf8', 'sha256': hashlib.sha256(body).hexdigest(), 'capture': report})
    return [descriptor, page, script, dom, report, permission, spec,
        {'dom': 'auxiliary/' + hashlib.sha256(dom).hexdigest(), 'api': 'auxiliary/' + hashlib.sha256(raw).hexdigest(),
         'shell': 'auxiliary/' + hashlib.sha256(page).hexdigest(), 'script': 'auxiliary/' + hashlib.sha256(script).hexdigest()}]


def fixture(entry):
    return captured_event_record(*fixture_args(entry))


class AuxiliaryHeadTest(auxiliary.AuxiliaryParentTest):
    def setup_head(self):
        self.institution_link()
        entry, outcome, _ = self.acquire()
        self.assertEqual(outcome, 'organizer_reader_ready')
        record, receipt = fixture(entry)
        self.source = entry['id']
        with self.repo.connection() as db:
            self.reader_revision = reader_status(db, self.source)['reader_revision']
            retain_auxiliary_head(db, self.source, self.reader_revision, 1, receipt)
        return record, receipt

    def test_current_parent_and_one_event_map_are_required(self):
        record, receipt = self.setup_head()
        with self.repo.connection() as db:
            require_auxiliary_head(db, self.source, self.reader_revision, record)
        registry = SourceRegistry(self.repo)
        entry = registry.get(self.source)
        entry['authority_status'] = 'rejected'
        registry.revise(entry, entry['revision'], 'isolated parent withdrawal')
        with self.repo.connection() as db, self.assertRaises(RouteChanged):
            require_auxiliary_head(db, self.source, self.reader_revision, record)

    def test_changed_exposed_title_or_attachment_cannot_borrow_original_head_proof(self):
        record, _ = self.setup_head()
        for field in ('title', 'attachment'):
            changed = copy.deepcopy(record)
            if field == 'title':
                changed['title'] = 'Unrelated concurso'
            else:
                changed['observed_links'][0]['url'] = 'https://unrelated.example.org/other.pdf'
            with self.subTest(field=field), self.repo.connection() as db, self.assertRaisesRegex(ValueError, 'semantic proof'):
                require_auxiliary_head(db, self.source, self.reader_revision, changed)

    def test_removed_and_restored_event_generate_current_workspace_invalidation(self):
        record, receipt = self.setup_head()
        fingerprint = auxiliary_fingerprint(auxiliary_reference(record), self.reader_revision)
        # Unit-level cache pointer, not a claim that auxiliary admission is wired.
        workspace = {'identity_evidence': {'source_id': self.source, 'record_key': record['record_key'], 'record_revision': 1}}
        with self.repo.connection() as db:
            db.execute("UPDATE contest_workspaces SET payload=? WHERE id='workspace'", (encode(workspace),))
            db.execute('INSERT INTO ingestion_hierarchy_dependencies VALUES (?,?,?,?,?,?)',
                ('workspace', self.source, receipt['url'], record['record_key'], 1, fingerprint))
            withdrawn = {**receipt, 'auxiliary_map': {}}
            retain_auxiliary_head(db, self.source, self.reader_revision, 2, withdrawn)
            with self.assertRaises(RouteChanged):
                require_auxiliary_head(db, self.source, self.reader_revision, record)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_invalidations').fetchone()[0], 1)
            retain_auxiliary_head(db, self.source, self.reader_revision, 3, receipt)
            require_auxiliary_head(db, self.source, self.reader_revision, record)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_invalidations').fetchone()[0], 2)

    def test_recipe_script_reader_and_decoder_changes_cannot_consume_old_membership(self):
        record, receipt = self.setup_head()
        with self.repo.connection() as db:
            with self.assertRaises(RouteChanged):
                require_auxiliary_head(db, self.source, self.reader_revision + 1, record)
            changed = copy.deepcopy(receipt)
            changed['auxiliary_map'][record['record_key']]['recipe_digest'] = '0' * 64
            with self.assertRaises(ValueError):
                retain_auxiliary_head(db, self.source, self.reader_revision, 2, changed)
            withdrawn = {**receipt, 'auxiliary_map': {}}
            retain_auxiliary_head(db, self.source, self.reader_revision, 2, withdrawn)
            with self.assertRaises(RouteChanged):
                require_auxiliary_head(db, self.source, self.reader_revision, record)
        malformed = copy.deepcopy(record)
        malformed['record_locator']['semantic_digest'] = '0' * 64
        with self.assertRaises(ValueError):
            auxiliary_reference(malformed)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class AuxiliaryHeadPostgresTest(AuxiliaryHeadTest):
    repository = contracts.IngestionPostgresTest.repository


if __name__ == '__main__':
    unittest.main()
