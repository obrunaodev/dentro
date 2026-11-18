"""Real PostgreSQL proof of route-fenced handoff checkpoints and exact resumption."""
from concurrent.futures import ThreadPoolExecutor
import copy
import os
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from uuid import uuid4
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'institutions'))
from rebuild.blind.test_handoff import NOTICE, POLICY, ROOT, EVENT, WINDOW, receipt
from rebuild.institutions.sync import connect
from rebuild.institutions.source import canonical, digest
from rebuild.listings.routes import register, revoke, recover
from rebuild.listings.runner import run
from rebuild.listings.store import StalePage

AUTHORITY = {'authority_url': 'https://authority.gov.br/official', 'scope': 'Official concurso sources',
             'link_text': 'Official concurso sources', 'effective_from': '2026-01-01',
             'effective_until': '2026-12-31', 'adapter': 'handoff-v1'}


def configuration(revision=1):
    return {'adapter': 'handoff-v1', 'revision': revision, 'pages': [ROOT],
            'handoff': {'notice': copy.deepcopy(NOTICE), 'policy': copy.deepcopy(POLICY), 'window': list(WINDOW)}}


def graph(extra=False):
    links = '<li>10/11/2026 <a href="a.pdf">A</a></li><li>11/11/2026 <a href="b.pdf">B</a></li>'
    if extra:
        links += '<li>10/11/2026 <a href="extra.pdf">Extra edition</a></li>'
    return {ROOT: '<a href="edicao">Concurso Público 007/2026</a>', EVENT: links,
            ROOT + 'a.pdf': b'%PDF-1.4 A', ROOT + 'b.pdf': b'%PDF-1.4 B', ROOT + 'extra.pdf': b'%PDF-1.4 Extra'}


def transport(pages, calls, interrupt=None):
    def fetcher(url, allowed, deadline, *, max_bytes):
        calls.append(url)
        if url == interrupt:
            raise OSError('synthetic interrupted transfer')
        value = pages[url]
        return receipt(url, value, 'application/pdf' if isinstance(value, bytes) else 'text/html')
    return fetcher


class InterruptedFrontierUpdate(psycopg.Connection):
    def execute(self, query, *args, **kwargs):
        cursor = super().execute(query, *args, **kwargs)
        if str(query).lstrip().startswith('UPDATE public.dentro_iaia_discovery_frontier'):
            raise ConnectionError('synthetic SQL interruption after all observation writes')
        return cursor


class DurableHandoffTests(unittest.TestCase):
    def setUp(self):
        self.connection = connect()
        self.source = 'c-integrated-' + uuid4().hex
        self.inputs = configuration()
        register(self.connection, self.source, 'handoff', AUTHORITY, self.inputs)

    def tearDown(self):
        with self.connection.transaction():
            self.connection.execute('DELETE FROM public.dentro_iaia_listing_edition_version WHERE source_key=%s', (self.source,))
            scans = [row[0] for row in self.connection.execute('''SELECT scan_id FROM public.dentro_iaia_listing_scan
                WHERE source_key=%s''', (self.source,)).fetchall()]
            for table in ('discovery_candidate', 'discovery_frontier', 'listing_item', 'listing_page', 'listing_scan'):
                self.connection.execute(f'DELETE FROM public.dentro_iaia_{table} WHERE scan_id=ANY(%s)', (scans,))
            self.connection.execute('DELETE FROM public.dentro_iaia_listing_route WHERE source_key=%s', (self.source,))
        self.connection.close()

    def versions(self):
        return self.connection.execute('''SELECT native_id,item FROM public.dentro_iaia_listing_edition_version
            WHERE source_key=%s ORDER BY native_id,item_digest''', (self.source,)).fetchall()

    def execute(self, inputs=None, **options):
        return run(self.connection, self.source, 'handoff', self.inputs if inputs is None else inputs,
                   route_generation=1, **options)

    def test_process_crash_resume_retains_committed_document_and_pending_task(self):
        environment = dict(os.environ, C_DISCOVERY_CHILD=self.source, C_DISCOVERY_CRASH='before-last')
        child = subprocess.run([sys.executable, '-B', '-m', __name__], env=environment, capture_output=True, timeout=15)
        self.assertEqual(child.returncode, 74, child.stderr.decode())
        self.assertEqual(len(self.versions()), 1)
        calls = []
        with connect() as resumed:
            result = run(resumed, self.source, 'handoff', self.inputs, route_generation=1,
                         fetcher=transport(graph(), calls))
        self.assertTrue(result['terminal'])
        self.assertEqual(calls, [ROOT + 'b.pdf'])
        self.assertEqual(len(self.versions()), 2)
        self.assertEqual(result['pending_tasks'], 0)

    def test_lost_ack_and_task_budget_advance_without_prefix_replay(self):
        environment = dict(os.environ, C_DISCOVERY_CHILD=self.source, C_DISCOVERY_CRASH='after-commit')
        child = subprocess.run([sys.executable, '-B', '-m', __name__], env=environment, capture_output=True, timeout=15)
        self.assertEqual(child.returncode, 73, child.stderr.decode())
        calls = []
        result = self.execute(max_pages=1, fetcher=transport(graph(), calls))
        self.assertEqual((result['next_page'], result['pending_tasks']), (4, 0))
        self.assertEqual(calls, [ROOT + 'b.pdf'])
        self.assertEqual(self.execute(fetcher=transport(graph(), calls))['pages'], [])
        self.assertEqual(len(self.versions()), 2)

    def test_each_bounded_run_advances_pending_work(self):
        calls, cursors = [], []
        for _ in range(4):
            result = self.execute(max_pages=1, fetcher=transport(graph(), calls))
            cursors.append(result['next_page'])
        self.assertEqual(cursors, [1, 2, 3, 4])
        self.assertEqual(calls, [ROOT, EVENT, ROOT + 'a.pdf', ROOT + 'b.pdf'])
        self.assertTrue(result['terminal'])

    def test_navigation_redirect_preserves_requested_and_final_urls_through_resume(self):
        alias, final = ROOT + 'site/', ROOT + 'site/index'
        event, document = ROOT + 'site/edicao', ROOT + 'site/a.pdf'
        root_receipt = receipt(final, '<a href="edicao">Concurso Público 007/2026</a>')
        root_receipt.update(requested_url=ROOT, hops=[{'url': ROOT, 'status': 302},
                                                     {'url': alias, 'status': 302},
                                                     {'url': final, 'status': 200}])
        pages = {event: '<li>10/11/2026 <a href="a.pdf">Attachment</a></li>', document: b'%PDF-1.4 data'}
        calls = []
        remaining = transport(pages, calls)

        def fetch(url, allowed, deadline, *, max_bytes):
            if url == ROOT:
                calls.append(url)
                return root_receipt
            return remaining(url, allowed, deadline, max_bytes=max_bytes)

        first = self.execute(fetcher=fetch, max_pages=1)
        self.assertEqual((first['requests'], first['next_page']), (3, 1))
        completed = self.execute(fetcher=fetch)
        self.assertEqual(calls, [ROOT, event, document])
        self.assertEqual((completed['requests'], completed['acquired_documents']), (2, 1))
        self.assertEqual(self.execute(fetcher=fetch)['requests'], 0)
        stored = self.connection.execute('''SELECT source_url,body_digest,discovery_evidence
            FROM public.dentro_iaia_listing_page WHERE scan_id=%s ORDER BY page_number''', (first['scan_id'],)).fetchall()
        self.assertEqual(stored[0][:2], (ROOT, root_receipt['sha256']))
        self.assertEqual(stored[0][2]['receipt'], {k: v for k, v in root_receipt.items() if k != 'raw'})
        event_edge, = [edge for edge in stored[0][2]['edges'] if edge['kind'] == 'event']
        self.assertEqual((event_edge['parent_url'], event_edge['url']), (final, event))
        self.assertEqual(stored[1][2]['task']['parent'], final)
        self.assertEqual(self.versions()[0][1]['attachments'][0]['url'], document)

    def test_redirected_navigation_cache_cannot_authorize_a_selected_event(self):
        final = ROOT + 'index'
        root_receipt = receipt(final, f'<a href="{ROOT}">Concurso Público 007/2026</a>')
        root_receipt.update(requested_url=ROOT, hops=[{'url': ROOT, 'status': 302}, {'url': final, 'status': 200}])
        calls = []

        def fetch(url, allowed, deadline, *, max_bytes):
            calls.append(url)
            return root_receipt

        result = self.execute(fetcher=fetch)
        self.assertEqual(calls, [ROOT, ROOT])
        self.assertEqual((result['acquired_documents'], result['deferred_tasks']), (0, 1))
        failure, body = self.connection.execute('''SELECT discovery_evidence->'failure',body_digest
            FROM public.dentro_iaia_listing_page WHERE scan_id=%s AND page_number=1''', (result['scan_id'],)).fetchone()
        self.assertIn('Direct source receipt required', failure['reason'])
        self.assertIsNone(body)

    def test_navigation_redirect_hops_use_the_invocation_request_budget(self):
        paths = [ROOT + 'archive-' + str(index) for index in range(6)]
        listing = ''.join(f'<a href="{path}">Concursos Públicos</a>' for path in paths)
        calls = []

        def fetch(url, allowed, deadline, *, max_bytes):
            calls.append(url)
            if url == ROOT:
                return receipt(ROOT, listing)
            final = url + '/final'
            redirected = receipt(final, '<p>Official archive</p>')
            hops = [{'url': hop, 'status': 302} for hop in (url, url + '/1', url + '/2')]
            redirected.update(requested_url=url, hops=[*hops, {'url': final, 'status': 200}])
            return redirected

        first = self.execute(fetcher=fetch)
        self.assertEqual(calls, [ROOT, *paths[:5]])
        self.assertEqual((first['requests'], first['pending_tasks']), (21, 1))
        resumed = self.execute(fetcher=fetch)
        self.assertEqual(calls, [ROOT, *paths])
        self.assertEqual(resumed['requests'], 4)
        self.assertTrue(resumed['terminal'])

    def test_declared_latin1_organizer_event_retains_bytes_and_dated_caption(self):
        event = 'https://banca.org.br/events/7'
        document = 'https://files.org.br/public/lista.pdf'
        body = ('<meta charset="iso-8859-1"><li>10/11/2026 '
                f'<a href="{document}">Relação de inscrições</a></li>').encode('iso-8859-1')
        observed = {**receipt(event, body), 'http_content_type': 'text/html; charset=ISO-8859-1'}
        pages = {ROOT: f'<a href="{event}">Concurso Público 007/2026</a>',
                 event: observed, document: b'%PDF-1.4 observed'}

        def fetch(url, allowed, deadline, *, max_bytes):
            if url == event:
                return pages[event]
            return receipt(url, pages[url], 'application/pdf' if url == document else 'text/html')

        result = self.execute(fetcher=fetch)
        self.assertEqual(result['acquired_documents'], 1)
        self.assertEqual(self.versions()[0][1]['title'], 'Relação de inscrições')
        checksum, raw, header = self.connection.execute('''SELECT p.body_digest,d.raw_body,
                p.discovery_evidence->'receipt'->>'http_content_type'
            FROM public.dentro_iaia_listing_page p JOIN public.dentro_iaia_institution_document d
              ON d.document_digest=p.body_digest WHERE p.scan_id=%s AND p.source_url=%s''', (result['scan_id'], event)).fetchone()
        self.assertEqual((checksum, bytes(raw), header), (digest(body), body, observed['http_content_type']))

    def test_ambiguous_or_unproven_organizer_encoding_blocks_attachment_fetch(self):
        event = 'https://banca.org.br/events/7'
        document = 'https://files.org.br/public/lista.pdf'
        body = f'<li>10/11/2026 <a href="{document}">Relação</a></li>'.encode('iso-8859-1')
        for revision, (header, meta) in enumerate((
                (None, b'<meta charset="iso-8859-1">'),
                ('text/html', b'<meta charset="iso-8859-1">'),
                ('text/html; charset=windows-1252', b''),
                ('text/html; charset=ISO-8859-1; charset=UTF-8', b''),
                ('text/html; charset=ISO-8859-1', b'<meta charset="utf-8">'),
                ('text/html; charset=ISO-8859-1', b'<meta http-equiv="Content-Type" content="text/html; charset=utf-8">'),
        ), 1):
            with self.subTest(header=header, meta=meta):
                seen = []

                def fetch(url, allowed, deadline, *, max_bytes):
                    seen.append(url)
                    if url == ROOT:
                        return receipt(url, f'<a href="{event}">Concurso Público 007/2026</a>')
                    observed = receipt(url, meta + body)
                    if header is not None:
                        observed['http_content_type'] = header
                    return observed

                result = self.execute(configuration(revision), fetcher=fetch)
                self.assertEqual(seen, [ROOT, event])
                self.assertEqual(result['acquired_documents'], 0)
                gaps, = self.connection.execute('''SELECT discovery_evidence->'gaps'
                    FROM public.dentro_iaia_listing_page WHERE scan_id=%s AND source_url=%s''', (result['scan_id'], event)).fetchone()
                self.assertEqual([gap['kind'] for gap in gaps], ['blocked'])

    def test_unchanged_overlap_and_backdated_extra_create_only_one_version(self):
        first = self.execute(fetcher=transport(graph(), []))
        self.assertEqual(sum(page['new_versions'] for page in first['pages']), 2)
        unchanged = self.execute(configuration(2), fetcher=transport(graph(), []))
        self.assertEqual(sum(page['new_versions'] for page in unchanged['pages']), 0)
        extra = self.execute(configuration(3), fetcher=transport(graph(True), []))
        self.assertEqual(sum(page['new_versions'] for page in extra['pages']), 1)
        repeated = self.execute(configuration(4), fetcher=transport(graph(True), []))
        self.assertEqual(sum(page['new_versions'] for page in repeated['pages']), 0)
        self.assertEqual(len(self.versions()), 3)
        self.assertEqual(len({row[1]['publication_id'] for row in self.versions()}), 3)
        with self.connection.transaction():
            duplicated = self.connection.execute('''SELECT count(*) FROM public.dentro_iaia_listing_page p
                JOIN public.dentro_iaia_listing_scan s USING(scan_id)
                WHERE s.source_key=%s AND p.raw_body IS NOT NULL''', (self.source,)).fetchone()[0]
        self.assertEqual(duplicated, 0)

    def test_interrupted_io_preserves_exact_task_and_previous_observations(self):
        calls = []
        result = self.execute(fetcher=transport(graph(), calls, ROOT + 'b.pdf'), retry_clock=lambda: 1000)
        self.assertEqual(len(self.versions()), 1)
        self.assertEqual((result['deferred_tasks'], result['retry_waiting_tasks']), (1, 1))
        with self.connection.transaction():
            pending = self.connection.execute('''SELECT frontier->'deferred'
                FROM public.dentro_iaia_discovery_frontier f JOIN public.dentro_iaia_listing_scan s USING(scan_id)
                WHERE s.source_key=%s''', (self.source,)).fetchone()[0]
        self.assertEqual(pending[0]['task']['url'], ROOT + 'b.pdf')
        self.assertEqual(pending[0]['retry']['attempts'], 1)
        self.assertEqual(self.execute(fetcher=transport(graph(), []), retry_clock=lambda: 1029)['requests'], 0)
        resumed = []
        with connect() as connection:
            result = run(connection, self.source, 'handoff', self.inputs, route_generation=1,
                         fetcher=transport(graph(), resumed), retry_clock=lambda: 1030)
        self.assertEqual(resumed, [ROOT + 'b.pdf'])
        self.assertEqual((result['next_page'], result['acquired_documents'], result['deferred_tasks']), (5, 2, 0))

    def test_revocation_fences_inflight_source_response(self):
        fetched, resume = threading.Event(), threading.Event()
        def delayed(url, allowed, deadline, *, max_bytes):
            value = transport(graph(), [])(url, allowed, deadline, max_bytes=max_bytes)
            fetched.set()
            self.assertTrue(resume.wait(5))
            return value
        def worker():
            with connect() as connection:
                return run(connection, self.source, 'handoff', self.inputs, route_generation=1, fetcher=delayed)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(worker)
            self.assertTrue(fetched.wait(5))
            revoke(self.connection, self.source, 'handoff', 1, 'synthetic revoked source')
            resume.set()
            with self.assertRaises(StalePage):
                pending.result(timeout=5)
        self.assertEqual(self.versions(), [])
        with self.assertRaises(StalePage):
            self.execute(fetcher=transport(graph(), []))

    def test_event_scope_and_undated_gap_survive_checkpoint(self):
        pages = graph()
        pages[EVENT] += '<a href="unknown.pdf">Anexo</a><li>10/11/2026 <a href="edicao?other=8">Resultados</a></li>'
        calls = []
        result = self.execute(fetcher=transport(pages, calls))
        self.assertNotIn(ROOT + 'unknown.pdf', calls)
        self.assertNotIn(EVENT + '?other=8', calls)
        with self.connection.transaction():
            evidence = [row[0] for row in self.connection.execute('''SELECT discovery_evidence
                FROM public.dentro_iaia_listing_page WHERE scan_id=%s''', (result['scan_id'],)).fetchall()]
        self.assertTrue(any('date unavailable' in gap['reason'] for page in evidence for gap in page['gaps']))
        self.assertEqual(result['status'], 'incomplete')

    def test_independent_replacement_refuses_empty_shell_and_fences_old_route(self):
        new_root = ROOT + 'moved'
        replacement = configuration(2)
        replacement['pages'] = [new_root]
        replacement['handoff']['notice']['text'] = NOTICE['text'].replace(ROOT, new_root)
        authority = f'<a href="{new_root}">{AUTHORITY["link_text"]}</a>'.encode()
        for body in (b'<html></html>', b'<script src="reader.js"></script>',
                     b'<a href="/privacy">Privacy</a>',
                     b'<li>10/11/2026 <a href="https://evil.example/a.pdf">Anexo</a></li>'):
            with self.assertRaisesRegex(ValueError, 'no supported static handoff rows'):
                recover(self.connection, self.source, 'handoff', 1, replacement, '2026-11-17',
                        fetcher=lambda url, deadline: authority if url == AUTHORITY['authority_url'] else body)
        root_body = '<a href="edicao">Concurso Público 007/2026</a>'.encode()
        def replacement_transport(url, deadline):
            return authority if url == AUTHORITY['authority_url'] else root_body
        generation = recover(self.connection, self.source, 'handoff', 1, replacement, '2026-11-17',
                             fetcher=replacement_transport)
        self.assertEqual(generation, 2)
        self.assertEqual(recover(self.connection, self.source, 'handoff', 1, replacement, '2026-11-17',
                                 fetcher=replacement_transport), 2)
        with self.assertRaises(StalePage):
            self.execute(fetcher=transport(graph(), []))
        pages = {**graph(), new_root: root_body.decode()}
        result = run(self.connection, self.source, 'handoff', replacement, route_generation=2,
                     fetcher=transport(pages, []))
        self.assertTrue(result['terminal'])
        self.assertEqual(len(self.versions()), 2)

    def test_alias_origin_update_keeps_page_counts_and_one_material_version(self):
        def component(path):
            return ('<div class="docman_document" itemtype="https://schema.org/CreativeWork">'
                    f'<a href="{path}" data-id="100"><span itemprop="name">Same title</span></a>'
                    '<time itemprop="datePublished" datetime="2026-11-10">10 Novembro 2026</time></div>')
        pages = {ROOT: graph()[ROOT], EVENT: component('a.pdf') + '<a rel="next" href="page2">Próxima</a>',
                 ROOT + 'a.pdf': b'%PDF-1.4 retained', ROOT + 'page2': component('alias.pdf')}
        calls = []
        result = self.execute(fetcher=transport(pages, calls))
        self.assertTrue(result['terminal'])
        self.assertNotIn(ROOT + 'alias.pdf', calls)
        self.assertEqual(len(self.versions()), 1)
        with self.connection.transaction():
            document = self.connection.execute('''SELECT document FROM public.dentro_iaia_discovery_candidate
                WHERE scan_id=%s''', (result['scan_id'],)).fetchone()[0]
            counts = self.connection.execute('''SELECT p.page_number,p.item_count,count(i.*)
                FROM public.dentro_iaia_listing_page p LEFT JOIN public.dentro_iaia_listing_item i
                  USING(scan_id,page_number) WHERE p.scan_id=%s GROUP BY p.page_number,p.item_count''',
                (result['scan_id'],)).fetchall()
        self.assertEqual(len(document['listing_origins']), 2)
        self.assertTrue(all(stored == actual for _, stored, actual in counts))

    def test_definite_failure_defers_once_and_does_not_starve_later_document(self):
        calls = []
        def fetcher(url, allowed, deadline, *, max_bytes):
            calls.append(url)
            if url == ROOT + 'a.pdf':
                raise ValueError('Handoff response byte limit exceeded')
            return transport(graph(), [])(url, allowed, deadline, max_bytes=max_bytes)
        result = self.execute(fetcher=fetcher)
        self.assertEqual((result['documents'], result['acquired_documents'], result['deferred_tasks']), (2, 1, 1))
        self.assertEqual(result['status'], 'bounded')
        self.assertEqual(calls, [ROOT, EVENT, ROOT + 'a.pdf', ROOT + 'b.pdf'])
        unchanged = self.execute(fetcher=fetcher)
        self.assertEqual(unchanged['requests'], 0)
        self.assertEqual(unchanged['pages'], [])
        retried = self.execute(fetcher=fetcher, retry_deferred=True)
        self.assertEqual(retried['requests'], 1)
        self.assertEqual(retried['deferred_tasks'], 1)
        self.assertEqual(calls.count(ROOT + 'a.pdf'), 2)
        recovered = self.execute(fetcher=transport(graph(), []), retry_deferred=True)
        self.assertEqual((recovered['acquired_documents'], recovered['deferred_tasks']), (2, 0))
        self.assertEqual(len(self.versions()), 2)
        with self.connection.transaction():
            failures = self.connection.execute('''SELECT body_digest,discovery_evidence->'failure'
                FROM public.dentro_iaia_listing_page WHERE scan_id=%s AND discovery_evidence ? 'failure' ''',
                (result['scan_id'],)).fetchall()
        self.assertEqual(len(failures), 2)
        self.assertTrue(all(body is None and failure['kind'] == 'bounded' for body, failure in failures))

    def test_late_sql_failure_rolls_back_entire_graph_checkpoint(self):
        result = self.execute(max_pages=2, fetcher=transport(graph(), []))
        scan = result['scan_id']
        before = self.connection.execute('''SELECT frontier FROM public.dentro_iaia_discovery_frontier
            WHERE scan_id=%s''', (scan,)).fetchone()[0]
        pages = graph()
        pages[ROOT + 'a.pdf'] = b'%PDF-1.4 unique rollback ' + uuid4().hex.encode()
        with InterruptedFrontierUpdate.connect(os.environ['DATABASE_DSN'], autocommit=True,
                password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as interrupted:
            with self.assertRaises(ConnectionError):
                run(interrupted, self.source, 'handoff', self.inputs, route_generation=1, fetcher=transport(pages, []))
        with self.connection.transaction():
            self.assertEqual(self.connection.execute('''SELECT frontier FROM public.dentro_iaia_discovery_frontier
                WHERE scan_id=%s''', (scan,)).fetchone()[0], before)
            self.assertEqual(self.connection.execute('''SELECT next_page FROM public.dentro_iaia_listing_scan
                WHERE scan_id=%s''', (scan,)).fetchone()[0], 2)
            self.assertEqual(self.connection.execute('''SELECT count(*) FROM public.dentro_iaia_listing_page
                WHERE scan_id=%s''', (scan,)).fetchone()[0], 2)
            self.assertIsNone(self.connection.execute('''SELECT 1 FROM public.dentro_iaia_institution_document
                WHERE document_digest=%s''', (digest(pages[ROOT + 'a.pdf']),)).fetchone())
            statuses = self.connection.execute('''SELECT document->>'download_status'
                FROM public.dentro_iaia_discovery_candidate WHERE scan_id=%s''', (scan,)).fetchall()
        self.assertEqual(statuses, [('discovered',), ('discovered',)])
        self.assertEqual(self.versions(), [])
        self.assertTrue(self.execute(fetcher=transport(pages, []))['terminal'])

    def test_http_503_stays_pending_but_403_defers_without_starvation(self):
        def failing(status):
            def fetcher(url, allowed, deadline, *, max_bytes):
                if url == ROOT + 'a.pdf':
                    raise ValueError('Official handoff source HTTP ' + str(status))
                return transport(graph(), [])(url, allowed, deadline, max_bytes=max_bytes)
            return fetcher
        first = self.execute(fetcher=failing(503), retry_clock=lambda: 1000)
        self.assertEqual((first['acquired_documents'], first['retry_waiting_tasks']), (1, 1))
        self.assertEqual(self.execute(fetcher=failing(403), retry_clock=lambda: 1029)['requests'], 0)
        result = self.execute(fetcher=failing(403), retry_clock=lambda: 1030)
        self.assertEqual((result['acquired_documents'], result['deferred_tasks']), (1, 1))
        self.assertEqual(result['retry_waiting_tasks'], 0)
        self.assertEqual(result['status'], 'bounded')
        self.assertEqual(self.execute(fetcher=failing(403))['requests'], 0)

    def test_transient_navigation_branch_does_not_starve_independent_documents(self):
        pages = graph()
        pages[ROOT] = '<a href="archive">Concursos Públicos</a>' + pages[ROOT]
        calls = []
        result = self.execute(fetcher=transport(pages, calls, ROOT + 'archive'), retry_clock=lambda: 1000)
        self.assertEqual((result['acquired_documents'], result['retry_waiting_tasks']), (2, 1))
        self.assertEqual(calls, [ROOT, ROOT + 'archive', EVENT, ROOT + 'a.pdf', ROOT + 'b.pdf'])
        early = []
        self.assertEqual(self.execute(fetcher=transport(pages, early), retry_clock=lambda: 1029)['requests'], 0)
        self.assertEqual(early, [])
        pages[ROOT + 'archive'] = '<div>Historical source with no supported rows</div>'
        due = []
        recovered = self.execute(fetcher=transport(pages, due), retry_clock=lambda: 1030)
        self.assertEqual(due, [ROOT + 'archive'])
        self.assertEqual((recovered['acquired_documents'], recovered['deferred_tasks']), (2, 0))
        self.assertEqual(len(self.versions()), 2)

    def test_transient_retry_budget_exhausts_and_operator_grant_preserves_attempts(self):
        calls = []
        fetcher = transport(graph(), calls, ROOT + 'a.pdf')
        first = self.execute(fetcher=fetcher, retry_clock=lambda: 1000)
        self.assertEqual(first['retry_waiting_tasks'], 1)
        second = self.execute(fetcher=fetcher, retry_clock=lambda: 1030)
        self.assertEqual(second['retry_waiting_tasks'], 1)
        self.assertEqual(self.execute(fetcher=fetcher, retry_clock=lambda: 1089)['requests'], 0)
        third = self.execute(fetcher=fetcher, retry_clock=lambda: 1090)
        self.assertEqual((third['retry_exhausted_tasks'], third['retry_waiting_tasks']), (1, 0))
        self.assertIsNone(third['next_retry_at'])
        self.assertEqual(self.execute(fetcher=fetcher, retry_clock=lambda: 99999)['requests'], 0)
        granted = self.execute(fetcher=fetcher, retry_clock=lambda: 99999, retry_deferred=True)
        self.assertEqual((granted['requests'], granted['retry_exhausted_tasks']), (1, 1))
        self.assertEqual(calls.count(ROOT + 'a.pdf'), 4)
        with self.connection.transaction():
            retries = [row[0] for row in self.connection.execute('''SELECT discovery_evidence->'failure'->'retry'
                FROM public.dentro_iaia_listing_page WHERE scan_id=%s AND discovery_evidence ? 'failure'
                ORDER BY page_number''', (first['scan_id'],)).fetchall()]
        self.assertEqual([retry['attempts'] for retry in retries], [1, 2, 3, 4])
        self.assertEqual([retry['operator_grant'] for retry in retries], [False, False, False, True])

    def test_retry_backoff_starts_at_failure_time_after_slow_request(self):
        now = [1000]
        def slow(url, allowed, deadline, *, max_bytes):
            if url == ROOT + 'a.pdf':
                now[0] = 1050
                raise OSError('synthetic slow interrupted request')
            return transport(graph(), [])(url, allowed, deadline, max_bytes=max_bytes)
        result = self.execute(fetcher=slow, retry_clock=lambda: now[0])
        self.assertEqual(result['next_retry_at'], '1970-01-01T00:18:00+00:00')
        calls = []
        self.assertEqual(self.execute(fetcher=transport(graph(), calls), retry_clock=lambda: 1079)['requests'], 0)
        self.assertEqual(calls, [])
        due = self.execute(fetcher=transport(graph(), calls), retry_clock=lambda: 1080)
        self.assertEqual((due['requests'], due['acquired_documents']), (1, 2))
        self.assertEqual(calls, [ROOT + 'a.pdf'])

    def test_crash_after_due_promotion_preserves_retry_counter_and_exact_work(self):
        self.execute(fetcher=transport(graph(), [], ROOT + 'a.pdf'), retry_clock=lambda: 1000)
        environment = dict(os.environ, C_DISCOVERY_CHILD=self.source, C_DISCOVERY_CRASH='retry-before-a')
        child = subprocess.run([sys.executable, '-B', '-m', __name__], env=environment, capture_output=True, timeout=15)
        self.assertEqual(child.returncode, 75, child.stderr.decode())
        with self.connection.transaction():
            frontier = self.connection.execute('''SELECT frontier FROM public.dentro_iaia_discovery_frontier f
                JOIN public.dentro_iaia_listing_scan s USING(scan_id) WHERE s.source_key=%s''',
                (self.source,)).fetchone()[0]
        self.assertEqual(len(frontier['queue']), 1)
        self.assertEqual(frontier['queue'][0]['url'], ROOT + 'a.pdf')
        self.assertEqual(frontier['queue'][0]['retry_attempts'], 1)
        calls = []
        with connect() as connection:
            result = run(connection, self.source, 'handoff', self.inputs, route_generation=1,
                         fetcher=transport(graph(), calls), retry_clock=lambda: 1030)
        self.assertEqual(calls, [ROOT + 'a.pdf'])
        self.assertEqual((result['acquired_documents'], result['deferred_tasks']), (2, 0))

    def test_competing_workers_coalesce_one_graph_checkpoint(self):
        barrier = threading.Barrier(2)
        def worker():
            with connect() as connection:
                def fetcher(url, allowed, deadline, *, max_bytes):
                    self.assertEqual(connection.info.transaction_status.name, 'IDLE')
                    barrier.wait(timeout=5)
                    return transport(graph(), [])(url, allowed, deadline, max_bytes=max_bytes)
                return run(connection, self.source, 'handoff', self.inputs, route_generation=1,
                           max_pages=1, fetcher=fetcher)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: worker(), range(2)))
        self.assertEqual(sorted(result['pages'][0]['replayed'] for result in results), [False, True])
        self.assertEqual([result['next_page'] for result in results], [1, 1])
        scan = results[0]['scan_id']
        self.assertEqual(self.connection.execute('''SELECT count(*) FROM public.dentro_iaia_listing_page
            WHERE scan_id=%s''', (scan,)).fetchone()[0], 1)


if __name__ == '__main__':
    if 'C_DISCOVERY_CHILD' in os.environ:
        mode = os.environ['C_DISCOVERY_CRASH']
        def child_fetch(url, allowed, deadline, *, max_bytes):
            if mode == 'before-last' and url == ROOT + 'b.pdf':
                os._exit(74)
            if mode == 'retry-before-a' and url == ROOT + 'a.pdf':
                os._exit(75)
            return transport(graph(), [])(url, allowed, deadline, max_bytes=max_bytes)
        with connect() as connection:
            run(connection, os.environ['C_DISCOVERY_CHILD'], 'handoff', configuration(), route_generation=1,
                max_pages=3 if mode == 'after-commit' else 10, fetcher=child_fetch,
                retry_clock=(lambda: 1030) if mode == 'retry-before-a' else __import__('time').time)
        os._exit(73)
    unittest.main()
