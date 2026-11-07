import hashlib
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from app.ingestion_candidate_jobs import admit_candidate
from app.ingestion_registry import bind_observed_channel, validate_reader_result
from app.ingestion_storage import transaction
from app.source_discovery import discover_target
from app.ingestion_authority import authority_current
from test_ingestion_directory import DirectoryConsumerAssertions
import test_ingestion_contracts as contracts


class TwoPageAssertions:
    def test_invalid_discovery_transaction_is_rejected(self):
        from app.discovery_registry import DiscoveryRegistry
        with self.assertRaisesRegex(ValueError, 'transaction'):
            DiscoveryRegistry(self.repo).record('directory:typed', 'unresolved', {}, 0, {}, transaction=object())

    def prepare_two_page(self):
        DirectoryConsumerAssertions.ready_directory(self)
        reader = {'scope_tag': 'section', 'scope_class': 'institution', 'identity_tag': 'h1',
                  'website_label': 'Site institucional'}
        fields = {name: {'tag': 'span', 'class': name} for name in
                  ('institution', 'institution_id', 'jurisdiction', 'branch', 'state', 'publisher_role')}
        parent = self.registry.get(self.parent['id'])
        parent['definition'] = {**parent['definition'], 'adapter': 'html', 'config': {
            'listing_tag': 'main', 'listing_class': 'directory', 'authority_directory': True,
            'directory_detail_reader': reader,
            'record_reader': {'record': {'tag': 'article', 'class': 'card'},
                              'link': {'tag': 'a', 'class': 'detail'}, 'fields': fields,
                              'kind': 'unresolved'}}}
        self.registry.revise(parent, parent['revision'], 'two-page fixture')
        self.parent = self.registry.get(parent['id'])
        with transaction(self.repo) as db:
            validate_reader_result(db, self.parent, {'status': 'sample_validated', 'enumeration_verified': True})
            bind_observed_channel(db, 'directory-records', {**self.parent['definition'], 'registry_id': self.parent['id']})
        job = DirectoryConsumerAssertions.prepare_directory_handoff(self, {'entry_tag': 'article',
            'detail_pages': True, 'detail_reader': reader})
        name = 'Instituto de Pesquisa'
        fields_html = ''.join(f'<span class="{key}">{value}</span>' for key, value in {
            'institution': name, 'institution_id': 'native-42', 'jurisdiction': 'state',
            'branch': 'executive', 'state': 'AA', 'publisher_role': 'institution'}.items())
        root = (f'<main class="directory"><article class="card"><a class="detail" '
                f'href="/journal/court">{name}</a>{fields_html}</article></main>').encode()
        detail = (f'<section class="institution"><h1>{name}</h1>'
                  '<a href="https://new-institution.example.org/">Site institucional</a></section>').encode()
        pages = {self.parent['url']: root, 'https://publisher.example.org/journal/court': detail}
        return job, pages

    def scan_two_page(self, job, pages):
        def fetch(url, **kwargs):
            self.assertEqual(kwargs['timeout'], 5)
            self.assertEqual(kwargs['permission'], {'roots': [self.parent['url']], 'exact': []})
            return pages[url]
        with patch('app.ingestion_directory_two_page.fetch', side_effect=fetch), \
                patch('app.source_agent.urlopen', side_effect=AssertionError('Model must not run')):
            return discover_target(self.repo, 'directory:typed', job)

    def retained_two_page(self):
        with self.repo.connection() as db:
            records = db.execute("SELECT payload FROM discovery_records WHERE source_id='directory-records'").fetchall()
        return next(json.loads(row['payload']) for row in records
                    if 'directory_detail' in json.loads(row['payload']).get('listing_evidence', {}))

    def test_official_job_replays_both_pages_and_approves_without_model(self):
        import time
        from app.dispatcher import dispatch_discovery
        job, pages = self.prepare_two_page()
        result = self.scan_two_page(job, pages)
        self.assertEqual(result['handoff_state'], 'requested')
        admission = self.queue.claim(['ingestion_admission'])
        self.assertIsNotNone(admission)
        self.assertEqual(admit_candidate(self.repo, admission).outcome, 'directory_approved')
        with self.repo.connection() as db:
            decision = json.loads(db.execute('SELECT payload FROM ingestion_directory_decisions').fetchone()[0])
        candidate = self.registry.get(decision['candidate_id'])
        self.assertEqual(candidate['url'], 'https://new-institution.example.org/')
        self.assertTrue(authority_current(self.repo, candidate['id']))
        receipt = candidate['authority_evidence']['receipt']
        self.assertEqual(receipt['sha256'], hashlib.sha256(pages[self.parent['url']]).hexdigest())
        self.assertEqual(receipt['directory_detail']['sha256'], hashlib.sha256(pages['https://publisher.example.org/journal/court']).hexdigest())
        with patch('app.source_agent.urlopen', side_effect=AssertionError('Model must not run')):
            dispatch_discovery(self.repo, self.queue, int(time.time()))
        self.assertIsNotNone(self.queue.get('source_validation:' + candidate['id']))

    def test_institution_heading_inside_detail_header_is_accepted(self):
        job, pages = self.prepare_two_page()
        detail_url = 'https://publisher.example.org/journal/court'
        pages[detail_url] = pages[detail_url].replace(b'<h1>', b'<header><h1>').replace(b'</h1>', b'</h1></header>')
        self.scan_two_page(job, pages)
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')

    def test_tampered_root_archive_cannot_approve(self):
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        record = self.retained_two_page()
        Path(os.environ['DENTRO_SOURCE_ARCHIVE'], record['listing_evidence']['archive_key']).write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError, 'integrity'):
            admit_candidate(self.repo, self.queue.claim(['ingestion_admission']))
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT payload FROM ingestion_directory_decisions').fetchone())

    def test_tampered_detail_archive_cannot_approve(self):
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        detail = self.retained_two_page()['listing_evidence']['directory_detail']
        Path(os.environ['DENTRO_SOURCE_ARCHIVE'], detail['archive_key']).write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError, 'integrity'):
            admit_candidate(self.repo, self.queue.claim(['ingestion_admission']))
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT payload FROM ingestion_directory_decisions').fetchone())

    def test_conflicting_detail_identity_remains_pending(self):
        job, pages = self.prepare_two_page()
        pages['https://publisher.example.org/journal/court'] = b'<section class="institution"><h1>Other institution</h1><a href="https://new-institution.example.org/">Site institucional</a></section>'
        result = self.scan_two_page(job, pages)
        self.assertEqual(result['pending_detail_urls'], ['https://publisher.example.org/journal/court'])
        self.assertEqual(result['errors'][0]['error'], 'ValueError')
        self.assertIsNone(self.queue.claim(['ingestion_admission']))

    def test_one_detail_url_claimed_by_two_institutions_remains_pending(self):
        job, pages = self.prepare_two_page()
        root = pages[self.parent['url']]
        card = root[root.index(b'<article'):root.index(b'</article>') + len(b'</article>')]
        second = card.replace(b'Instituto de Pesquisa', b'Instituto Novo').replace(b'native-42', b'native-43')
        pages[self.parent['url']] = root.replace(b'</main>', second + b'</main>')
        with patch('app.ingestion_directory_two_page.fetch', side_effect=lambda url, **kwargs: pages[url]) as network:
            result = discover_target(self.repo, 'directory:typed', job)
        self.assertEqual(network.call_count, 1)
        self.assertEqual(result['errors'][0]['error'], 'DirectoryRowUnresolved')
        self.assertIsNone(self.queue.claim(['ingestion_admission']))

    def test_replay_rejects_a_detail_url_claimed_by_two_rows(self):
        from app.ingestion_authority import _archived_record, qualified_definition
        from collectors.sources import archive_response
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        record = self.retained_two_page()
        root = pages[self.parent['url']]
        card = root[root.index(b'<article'):root.index(b'</article>') + len(b'</article>')]
        second = card.replace(b'Instituto de Pesquisa', b'Instituto Novo').replace(b'native-42', b'native-43')
        altered = root.replace(b'</main>', second + b'</main>')
        digest = hashlib.sha256(altered).hexdigest()
        archive = archive_response('directory_test', altered, digest)
        record['listing_evidence'].update(sha256=digest, archive_key=archive)
        record['listing_evidence'].pop('encoding_evidence', None)
        with self.assertRaisesRegex(ValueError, 'multiple listing rows'):
            _archived_record(record, qualified_definition(self.registry.get(self.parent['id'])))

    def test_social_footer_and_ambiguous_sites_remain_pending(self):
        job, pages = self.prepare_two_page()
        detail_url = 'https://publisher.example.org/journal/court'
        cases = [
            b'<section class="institution"><h1>Instituto de Pesquisa</h1><a href="https://youtube.com/agency">Site institucional</a></section>',
            b'<section class="institution"><h1>Instituto de Pesquisa</h1><a href="https://new-institution.example.org/edital.pdf">Site institucional</a></section>',
            b'<section class="institution"><h1>Instituto de Pesquisa</h1><footer><a href="https://new-institution.example.org/">Site institucional</a></footer></section>',
            b'<section class="institution"><h1>Instituto de Pesquisa</h1><div hidden><a href="https://new-institution.example.org/">Site institucional</a></div></section>',
            b'<section class="institution"><h1>Instituto de Pesquisa</h1><div style="display:none"><a href="https://new-institution.example.org/">Site institucional</a></div></section>',
            b'<section class="institution"><h1>Instituto de Pesquisa</h1><a href="https://new-institution.example.org/">Site institucional</a><a href="https://other.example.org/">Site institucional</a></section>',
        ]
        for detail in cases:
            with self.subTest(detail=detail):
                pages[detail_url] = detail
                result = self.scan_two_page(job, pages)
                self.assertEqual(result['pending_detail_urls'], [detail_url])
                self.assertIsNone(self.queue.claim(['ingestion_admission']))

    def test_unmatched_directory_recipe_cannot_start_a_scan(self):
        job, pages = self.prepare_two_page()
        with self.repo.connection() as db:
            policy = json.loads(db.execute("SELECT payload FROM reference_datasets WHERE name='discovery_policy.json'").fetchone()['payload'])
            policy['official_directories'][0]['detail_reader']['website_label'] = 'Wrong label'
            db.execute("UPDATE reference_datasets SET payload=? WHERE name='discovery_policy.json'", (json.dumps(policy),))
        with patch('app.ingestion_directory_two_page.fetch', side_effect=AssertionError('No network allowed')):
            result = discover_target(self.repo, 'directory:typed', job)
        self.assertEqual(result['handoff_state'], 'blocked')
        self.assertIsNone(self.queue.claim(['ingestion_admission']))

    def test_wrong_or_missing_scope_cannot_fetch_or_approve_detail(self):
        job, pages = self.prepare_two_page()
        original = pages[self.parent['url']]
        cases = [(b'class="jurisdiction">state', b'class="jurisdiction">federal'),
                 (b'class="branch">executive', b'class="branch">judiciary'),
                 (b'class="state">AA', b'class="state">BB'),
                 (b'class="institution_id">native-42', b'class="institution_id">'),
                 (b'class="publisher_role">institution', b'class="publisher_role">gazette')]
        for old, new in cases:
            with self.subTest(old=old):
                pages[self.parent['url']] = original.replace(old, new)
                with patch('app.ingestion_directory_two_page.fetch', side_effect=lambda url, **kwargs: pages[url]) as network:
                    result = discover_target(self.repo, 'directory:typed', job)
                self.assertEqual(network.call_count, 1)
                self.assertTrue(result['errors'])
                self.assertIsNone(self.queue.claim(['ingestion_admission']))

    def test_failed_detail_does_not_starve_later_entries_across_retries(self):
        job, pages = self.prepare_two_page()
        root = pages[self.parent['url']]
        card = root[root.index(b'<article'):root.index(b'</article>') + len(b'</article>')]
        second = card.replace(b'Instituto de Pesquisa', b'Instituto Novo').replace(b'native-42', b'native-43').replace(b'/journal/court', b'/journal/second')
        pages[self.parent['url']] = root.replace(b'</main>', second + b'</main>')
        pages['https://publisher.example.org/journal/court'] = b'<section class="institution"><h1>Wrong name</h1></section>'
        pages['https://publisher.example.org/journal/second'] = b'<section class="institution"><h1>Instituto Novo</h1><a href="https://another.example.org/">Site institucional</a></section>'
        first = self.scan_two_page(job, pages)
        self.assertEqual(len(first['pending_detail_urls']), 2)
        second = self.scan_two_page(job, pages)
        self.assertEqual(second['pending_detail_urls'], ['https://publisher.example.org/journal/court'])
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')
        with self.repo.connection() as db:
            decision = json.loads(db.execute('SELECT payload FROM ingestion_directory_decisions').fetchone()[0])
        self.assertEqual(self.registry.get(decision['candidate_id'])['url'], 'https://another.example.org/')

    def test_legacy_scan_checkpoint_does_not_skip_typed_handoff(self):
        job, pages = self.prepare_two_page()
        legacy = {'sha256': hashlib.sha256(pages[self.parent['url']]).hexdigest(), 'complete_scan': False,
                  'processed_detail_urls': ['https://publisher.example.org/journal/court'], 'candidate_ids': ['legacy']}
        with self.repo.connection() as db:
            db.execute("UPDATE discovery_targets SET result=? WHERE id='directory:typed'", (json.dumps(legacy),))
        result = self.scan_two_page(job, pages)
        self.assertEqual(result['records_retained'], 1)
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')

    def test_listing_with_next_page_does_not_claim_a_complete_scan(self):
        job, pages = self.prepare_two_page()
        pages[self.parent['url']] = pages[self.parent['url']].replace(
            b'</main>', b'<a rel="next" href="/journal/page2">Next</a></main>')
        result = self.scan_two_page(job, pages)
        self.assertFalse(result['complete_scan'])
        self.assertFalse(result['complete'])
        self.assertEqual(result['next_page_url'], 'https://publisher.example.org/journal/page2')
        self.assertTrue(result['page_details_complete'])
        with patch('app.ingestion_directory_two_page.fetch', side_effect=lambda url, **kwargs: pages[url]) as network:
            discover_target(self.repo, 'directory:typed', job)
        self.assertEqual(network.call_count, 2)

    def test_revoked_parent_invalidates_queued_two_page_admission(self):
        from app.worker import process_job
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        parent = self.registry.get(self.parent['id'])
        parent['authority_status'] = 'rejected'
        self.registry.revise(parent, parent['revision'], 'revoked')
        outcome = process_job(self.repo, self.queue, self.queue.claim(['ingestion_admission']), '/tmp/unused-directory-snapshot')
        self.assertEqual(outcome, 'superseded')

    def test_revoking_parent_invalidates_an_approved_child(self):
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')
        with self.repo.connection() as db:
            decision = json.loads(db.execute('SELECT payload FROM ingestion_directory_decisions').fetchone()[0])
        parent = self.registry.get(self.parent['id'])
        parent['authority_status'] = 'rejected'
        self.registry.revise(parent, parent['revision'], 'revoked')
        self.assertFalse(authority_current(self.repo, decision['candidate_id']))

    def test_removing_detail_from_approval_proof_invalidates_authority(self):
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')
        with self.repo.connection() as db:
            decision = json.loads(db.execute('SELECT payload FROM ingestion_directory_decisions').fetchone()[0])
        candidate = self.registry.get(decision['candidate_id'])
        candidate['authority_evidence']['receipt'].pop('directory_detail')
        self.registry.revise(candidate, candidate['revision'], 'tampered proof fixture')
        self.assertFalse(authority_current(self.repo, decision['candidate_id']))

    def test_changed_detail_revokes_old_approval_until_replayed(self):
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')
        with self.repo.connection() as db:
            decision = json.loads(db.execute('SELECT payload FROM ingestion_directory_decisions').fetchone()[0])
        candidate_id = decision['candidate_id']
        self.assertTrue(authority_current(self.repo, candidate_id))
        self.scan_two_page(job, pages)
        self.assertTrue(authority_current(self.repo, candidate_id))
        self.assertIsNone(self.queue.claim(['ingestion_admission']))
        pages['https://publisher.example.org/journal/court'] = pages['https://publisher.example.org/journal/court'].replace(b'</section>', b'<p>Updated</p></section>')
        self.scan_two_page(job, pages)
        self.assertFalse(authority_current(self.repo, candidate_id))
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')
        self.assertTrue(authority_current(self.repo, candidate_id))

    def test_invalid_changed_detail_revokes_old_approval_and_remains_pending(self):
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')
        with self.repo.connection() as db:
            decision = json.loads(db.execute('SELECT payload FROM ingestion_directory_decisions').fetchone()[0])
        candidate = decision['candidate_id']
        self.assertTrue(authority_current(self.repo, candidate))
        detail_url = 'https://publisher.example.org/journal/court'
        original = pages[detail_url]
        pages[detail_url] = b'<section class="institution"><h1>Different institution</h1></section>'
        result = self.scan_two_page(job, pages)
        self.assertEqual(result['pending_detail_urls'], [detail_url])
        self.assertFalse(authority_current(self.repo, candidate))
        self.assertIsNone(self.queue.claim(['ingestion_admission']))
        pages[detail_url] = original
        self.scan_two_page(job, pages)
        self.assertTrue(authority_current(self.repo, candidate))

    def test_changed_reader_invalidates_two_page_authority(self):
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')
        with self.repo.connection() as db:
            decision = json.loads(db.execute('SELECT payload FROM ingestion_directory_decisions').fetchone()[0])
        self.assertTrue(authority_current(self.repo, decision['candidate_id']))
        parent = self.registry.get(self.parent['id'])
        parent['definition']['config']['directory_detail_reader']['website_label'] = 'Other label'
        self.registry.revise(parent, parent['revision'], 'changed reader')
        self.assertFalse(authority_current(self.repo, decision['candidate_id']))

    def test_changed_directory_policy_invalidates_two_page_authority(self):
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')
        with self.repo.connection() as db:
            decision = json.loads(db.execute('SELECT payload FROM ingestion_directory_decisions').fetchone()[0])
            policy = json.loads(db.execute("SELECT payload FROM reference_datasets WHERE name='discovery_policy.json'").fetchone()['payload'])
            policy['official_directories'][0]['detail_reader']['website_label'] = 'Changed label'
            db.execute("UPDATE reference_datasets SET payload=? WHERE name='discovery_policy.json'", (json.dumps(policy),))
        self.assertFalse(authority_current(self.repo, decision['candidate_id']))

    def test_unreadable_changed_root_invalidates_previous_child_authority(self):
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')
        with self.repo.connection() as db:
            decision = json.loads(db.execute('SELECT payload FROM ingestion_directory_decisions').fetchone()[0])
        self.assertTrue(authority_current(self.repo, decision['candidate_id']))
        old_root = pages[self.parent['url']]
        pages[self.parent['url']] = b'<html><h1>Unexpected site structure</h1></html>'
        result = self.scan_two_page(job, pages)
        self.assertEqual(result['handoff_state'], 'blocked')
        self.assertFalse(authority_current(self.repo, decision['candidate_id']))
        pages[self.parent['url']] = old_root
        self.scan_two_page(job, pages)
        self.assertTrue(authority_current(self.repo, decision['candidate_id']))

    def test_changed_root_requires_the_observed_row_to_be_reapproved(self):
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')
        with self.repo.connection() as db:
            decision = json.loads(db.execute('SELECT payload FROM ingestion_directory_decisions').fetchone()[0])
        candidate = decision['candidate_id']
        pages[self.parent['url']] += b'\n<!-- Directory update -->'
        self.scan_two_page(job, pages)
        self.assertFalse(authority_current(self.repo, candidate))
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')
        self.assertTrue(authority_current(self.repo, candidate))

    def test_scan_publishes_snapshot_and_admission_as_one_transaction(self):
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')
        with self.repo.connection() as db:
            decision = json.loads(db.execute('SELECT payload FROM ingestion_directory_decisions').fetchone()[0])
        candidate = decision['candidate_id']
        pages[self.parent['url']] += b'\n<!-- New listing -->'
        entered, release = Event(), Event()
        def fetch(url, **kwargs):
            if url != self.parent['url']:
                entered.set()
                if not release.wait(5):
                    raise TimeoutError('test did not release detail request')
            return pages[url]
        with patch('app.ingestion_directory_two_page.fetch', side_effect=fetch), ThreadPoolExecutor(max_workers=1) as pool:
            running = pool.submit(discover_target, self.repo, 'directory:typed', job)
            try:
                self.assertTrue(entered.wait(5))
                self.assertTrue(authority_current(self.repo, candidate))
                self.assertIsNone(self.queue.claim(['ingestion_admission']))
            finally:
                release.set()
            self.assertEqual(running.result(timeout=10)['handoff_state'], 'requested')
        self.assertFalse(authority_current(self.repo, candidate))
        self.assertIsNotNone(self.queue.claim(['ingestion_admission']))

    def test_expired_lease_during_detail_fetch_rolls_back_record(self):
        from app.job_queue import LeaseLost
        job, pages = self.prepare_two_page()
        def fetch(url, **kwargs):
            if url != self.parent['url']:
                with self.repo.connection() as db:
                    db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (job['id'],))
            return pages[url]
        with patch('app.ingestion_directory_two_page.fetch', side_effect=fetch), self.assertRaises(LeaseLost):
            discover_target(self.repo, 'directory:typed', job)
        self.assertIsNone(self.queue.claim(['ingestion_admission']))
        with self.repo.connection() as db:
            records = [json.loads(row['payload']) for row in db.execute("SELECT payload FROM discovery_records WHERE source_id='directory-records'")]
        self.assertFalse(any('directory_detail' in row.get('listing_evidence', {}) for row in records))

    def test_directory_policy_change_during_fetch_blocks_handoff(self):
        job, pages = self.prepare_two_page()
        def fetch(url, **kwargs):
            if url != self.parent['url']:
                with self.repo.connection() as db:
                    policy = json.loads(db.execute("SELECT payload FROM reference_datasets WHERE name='discovery_policy.json'").fetchone()['payload'])
                    policy['official_directories'][0]['detail_reader']['website_label'] = 'Changed label'
                    db.execute("UPDATE reference_datasets SET payload=? WHERE name='discovery_policy.json'", (json.dumps(policy),))
            return pages[url]
        with patch('app.ingestion_directory_two_page.fetch', side_effect=fetch):
            result = discover_target(self.repo, 'directory:typed', job)
        self.assertEqual(result['handoff_state'], 'blocked')
        self.assertIsNone(self.queue.claim(['ingestion_admission']))

    def test_directory_target_change_during_fetch_blocks_handoff(self):
        job, pages = self.prepare_two_page()
        def fetch(url, **kwargs):
            if url != self.parent['url']:
                with self.repo.connection() as db:
                    target = json.loads(db.execute("SELECT payload FROM discovery_targets WHERE id='directory:typed'").fetchone()['payload'])
                    target['state'] = 'BB'
                    db.execute("UPDATE discovery_targets SET payload=? WHERE id='directory:typed'", (json.dumps(target),))
            return pages[url]
        with patch('app.ingestion_directory_two_page.fetch', side_effect=fetch):
            result = discover_target(self.repo, 'directory:typed', job)
        self.assertEqual(result['handoff_state'], 'blocked')
        self.assertIsNone(self.queue.claim(['ingestion_admission']))

    def test_snapshot_change_during_approval_cannot_mark_candidate_approved(self):
        from collectors.archive import read_public_archive
        from app.worker import process_job
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        def read_and_change(*args):
            result = read_public_archive(*args)
            with self.repo.connection() as db:
                row = db.execute("SELECT result FROM discovery_targets WHERE id='directory:typed'").fetchone()
                current = json.loads(row['result'])
                current['sha256'] = 'f' * 64
                db.execute("UPDATE discovery_targets SET result=? WHERE id='directory:typed'", (json.dumps(current),))
            return result
        with patch('app.ingestion_directory_detail.read_public_archive', side_effect=read_and_change):
            outcome = process_job(self.repo, self.queue, self.queue.claim(['ingestion_admission']), '/tmp/unused-directory-snapshot')
        self.assertEqual(outcome, 'superseded')
        with self.repo.connection() as db:
            rows = db.execute('SELECT authority_status FROM registry_sources WHERE url=?',
                              ('https://new-institution.example.org/',)).fetchall()
        self.assertTrue(all(row['authority_status'] != 'approved' for row in rows))


class TwoPageSqliteTest(TwoPageAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(__import__('os').environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class TwoPagePostgresTest(TwoPageAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
