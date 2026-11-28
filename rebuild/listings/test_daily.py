"""Verify daily leases and reader checkpoints in isolated iaia PostgreSQL."""
from datetime import date, timedelta
from functools import partial
from html import escape
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg

from rebuild.core.encoding import digest
from rebuild.listings import daily, daily_edition_store, daily_mg_editions, daily_store, date_range
from rebuild.listings.pilot_schedule import PROFILES, ROOTS
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from rebuild.listings.range_mg_sweep import ROOT_ID
from rebuild.listings.routes import register, revoke
from rebuild.institutions.sync import connect
from rebuild.listings.test_daily_local_openings import document, mg_fixture
from rebuild.listings.test_durable_handoff import AUTHORITY, configuration, graph, transport
from rebuild.listings.test_range_mg_sweep import ARCHIVE, SCOPE, _html, url as gallery_url
from rebuild.blind.test_handoff import EVENT, POLICY, ROOT

MG_LEGACY_HOME = 'https://www.planejamento.mg.gov.br/'


class InterruptedSettlement(psycopg.Connection):
    """Simulate connection loss after a reader commits its final checkpoint."""

    def execute(self, query, *args, **kwargs):
        result = super().execute(query, *args, **kwargs)
        if query.lstrip().startswith('UPDATE public.dentro_iaia_source_recheck_schedule'):
            raise ConnectionError('daily settlement interrupted')
        return result


@unittest.skipUnless(os.environ.get('DATABASE_DSN'), 'isolated PostgreSQL candidate required')
class DailyTests(unittest.TestCase):
    def setUp(self):
        self.connection = self.enterContext(connect())
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.today = self.connection.execute(
            "SELECT (clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date").fetchone()[0]
        self.keys = []
        self.addCleanup(self._clear_schedules)

    def _clear_schedules(self):
        with self.connection.transaction():
            for table in ('source_recheck_observation', 'source_recheck_schedule'):
                self.connection.execute(f'DELETE FROM public.dentro_iaia_{table} WHERE schedule_key=ANY(%s)', (self.keys,))

    def _enroll_range(self, name, day=None, *, adapter='geography', root=None):
        root = root or 'daily-fixture-' + uuid4().hex
        url = 'https://' + name + '.example.org/'
        registry = self.work / (root + '.json')
        profiles = self.work / (root + '-profiles.json')
        registry.write_text(json.dumps({'roots': [{'id': root, 'kind': 'geographic_directory',
            'scope': 'synthetic official registry', 'branch': 'fixture', 'url': url}]}))
        profiles.write_text(json.dumps({'version': 1, 'profiles': {
            root: {'adapter': adapter, 'hosts': [name + '.example.org']}}}))
        due = self.today if day is None else day
        key = daily.enroll_range(self.connection, registry, profiles, root, due, 3)
        self.assertEqual(daily.enroll_range(self.connection, registry, profiles, root, due, 3), key)
        self.keys.append(key)
        return key, url

    def _enroll_handoff(self, *, day=None, expired=False):
        source = 'daily-fixture-' + uuid4().hex
        inputs = configuration()
        due = self.today if day is None else day
        authority = dict(AUTHORITY, effective_from='0001-01-01', effective_until='9999-12-31')
        if expired:
            authority['effective_until'] = due.isoformat()
            inputs['handoff']['window'] = [due.isoformat(), due.isoformat()]
        register(self.connection, source, 'handoff', authority, inputs)
        key = daily.enroll_handoff(self.connection, source, 'handoff', due)
        self.keys.append(key)
        return key, source

    def _ready_now(self, key):
        self.connection.execute('''UPDATE public.dentro_iaia_source_recheck_schedule
            SET available_at=clock_timestamp()-interval '1 second' WHERE schedule_key=%s''', (key,))

    def _expire(self, key):
        self.connection.execute('''UPDATE public.dentro_iaia_source_recheck_schedule
            SET leased_until=clock_timestamp()-interval '1 second' WHERE schedule_key=%s''', (key,))

    def _range_observer(self, network):
        return partial(date_range.observe, fetch_class=partial(OfficialFetch, network=network))

    def _enroll_mg(self, day=None):
        (root, url, profile), = date_range.roots_and_profiles(ROOTS, PROFILES, [ROOT_ID])
        root = dict(root, scope='MG gallery fixture ' + uuid4().hex)
        registry = self.work / 'mg-roots.json'
        registry.write_text(json.dumps({'roots': [{**root, 'url': url}]}))
        key = daily.enroll_range(self.connection, registry, PROFILES, ROOT_ID, day or self.today, 2)
        self.keys.append(key)
        self.connection.execute('''UPDATE public.dentro_iaia_source_recheck_schedule
            SET available_at=clock_timestamp()-interval '2 days' WHERE schedule_key=%s''', (key,))
        return key, (root, url, profile)

    def _mg_publisher(self, root, sites):
        _, directory, profile = root
        member = 'https://www.mg.gov.br/instituicao_unidade/seplag'
        year = (self.today - timedelta(days=5)).year
        links = [*sites, sites[0]]
        offers = ''.join(f'<a href="{escape(target)}">Edital Regional nº {index}/{year}</a>'
                         for index, target in enumerate(links, 1))
        return {
            directory: ('<div class="view-id-estrutura_do_governo"><div class="title-estrutura-governamental">'
                        f'<a href="{member}">{profile["institution_directory"]["member_label"]}</a></div></div>').encode(),
            member: f'<div class="field--name-field-pagina-na-internet"><a href="{MG_LEGACY_HOME}">Site</a></div>'.encode(),
            SCOPE: f'<a href="{ARCHIVE}">Concursos Públicos</a>'.encode(),
            ARCHIVE: offers.encode(),
            **{target: _html(target, f'document-{index}') for index, target in enumerate(sites)},
        }

    def _finish_mg_slices(self, key, first, observer):
        results = [first]
        for _ in range(40):
            if results[-1]['state'] != 'pending':
                break
            self._ready_now(key)
            results.append(daily.run_one(self.connection, self.work, range_observer=observer))
        return results

    def test_mg_daily_sweeps_all_unique_galleries_and_releases_sibling_queue(self):
        key, root = self._enroll_mg()
        sibling, sibling_url = self._enroll_range('parallel')
        sites = [gallery_url(field_tags_tid=f'Candidate {index}') for index in range(88)]
        failures = {sites[-9], sites[-2], sites[-1]}
        publisher = self._mg_publisher(root, sites)
        calls = []

        def network(target, *args, **kwargs):
            calls.append(target)
            if target == MG_LEGACY_HOME:
                return Response(target, b'', 301, {'location': SCOPE})
            if target in failures:
                return Response(target, b'', 404, {})
            return Response(target, b'[{"id":1}]' if target == sibling_url else publisher[target], 200, {})

        observer = self._range_observer(network)
        (self.work / 'checkpoints.jsonl').write_bytes(b'existing manual export')
        with patch('rebuild.listings.range_mg_sweep.OfficialFetch', partial(OfficialFetch, network=network)):
            first = daily.run_one(self.connection, self.work, range_observer=observer)
            self.assertEqual((first['schedule_key'], first['state']), (key, 'pending'))
            original = self.work / first['result']['mg_gallery_sweep']['gallery_checkpoint_file']
            retained = original.read_bytes()
            sibling_result = daily.run_one(self.connection, self.work, range_observer=observer)
            self.assertEqual((sibling_result['schedule_key'], sibling_result['state']), (sibling, 'complete'))
            results = self._finish_mg_slices(key, first, observer)

        sweeps = [row['result']['mg_gallery_sweep'] for row in results
                  if 'mg_edition_handoff' not in row['result']]
        self.assertEqual(len({source['run_id'] for source in sweeps}), 1)
        self.assertTrue(all(source['new_checkpoints'] <= 8 for source in sweeps))
        self.assertEqual(len({source[name] for source in sweeps
                              for name in ('roster_checkpoint_file', 'gallery_checkpoint_file')}), 2 * len(sweeps))
        final = sweeps[-1]
        self.assertEqual((results[-1]['state'], final['state'], final['task_count'], final['listed_candidates']),
                         ('incomplete', 'partial', 88, 89))
        self.assertEqual(final['states'], {'blocked': 3, 'checked': 85})
        self.assertEqual(final['retries_pending'], 0)
        self.assertEqual(final['transient_retries_pending'], 0)
        handoffs = [row['result']['mg_edition_handoff'] for row in results
                    if 'mg_edition_handoff' in row['result']]
        self.assertEqual(len({handoff['input_identity'] for handoff in handoffs}), 1)
        self.assertEqual((handoffs[-1]['state'], handoffs[-1]['inspected'], handoffs[-1]['gap_count']),
                         ('settled', 88, 88))
        self.assertIn('active_index_other_authorities_and_powers_unqualified', {gap['reason'] for gap in final['scope_gaps']})
        self.assertEqual(calls.count(ARCHIVE), 1)
        self.assertEqual([calls.count(target) for target in sites], [2 if target in failures else 1 for target in sites])
        self.assertEqual(original.read_bytes(), retained)
        self.assertEqual((self.work / 'checkpoints.jsonl').read_bytes(), b'existing manual export')
        self.assertEqual(daily.run_one(self.connection, self.work, range_observer=observer), {'state': 'idle'})

    def test_mg_daily_retries_a_blocked_roster_once(self):
        key, root = self._enroll_mg()
        calls = []

        def network(target, *args, **kwargs):
            calls.append(target)
            return Response(target, b'', 404, {})

        with patch('rebuild.listings.range_mg_sweep.OfficialFetch', partial(OfficialFetch, network=network)):
            first = daily.run_one(self.connection, self.work)
            self._ready_now(key)
            final = daily.run_one(self.connection, self.work)
            self.assertEqual(daily.run_one(self.connection, self.work), {'state': 'idle'})

        self.assertEqual((first['state'], final['state']), ('pending', 'incomplete'))
        self.assertEqual(final['result']['mg_gallery_sweep']['state'], 'blocked')
        self.assertEqual(final['result']['run_id'], first['result']['run_id'])
        self.assertNotEqual(final['result']['checkpoint_file'], first['result']['checkpoint_file'])
        self.assertEqual(calls, [root[1], root[1]])

    def test_checked_mg_galleries_leave_daily_authority_scope_incomplete(self):
        key, root = self._enroll_mg()
        publisher = self._mg_publisher(root, [gallery_url(field_tags_tid=uuid4().hex)])

        def network(target, *args, **kwargs):
            if target == MG_LEGACY_HOME:
                return Response(target, b'', 301, {'location': SCOPE})
            return Response(target, publisher[target], 200, {})

        with patch('rebuild.listings.range_mg_sweep.OfficialFetch', partial(OfficialFetch, network=network)):
            transition = daily.run_one(self.connection, self.work)
            self.assertEqual((transition['state'], transition['result']['phase']),
                             ('pending', daily_mg_editions.PHASE))
            self._ready_now(key)
            with connect() as restarted:
                result = daily.run_one(restarted, self.work)
        sweep = result['result']['mg_gallery_sweep']
        self.assertEqual(sweep, transition['result']['mg_gallery_sweep'])
        self.assertEqual((result['state'], sweep['state'], sweep['task_count']), ('incomplete', 'complete', 1))
        self.assertIn('active_index_unlisted_contests_unqualified', {gap['reason'] for gap in sweep['scope_gaps']})

    def test_mg_memo_requires_current_retained_gallery(self):
        key, root = self._enroll_mg(self.today - timedelta(days=3))
        site = gallery_url(field_tags_tid=uuid4().hex)
        publisher = self._mg_publisher(root, [site])

        def network(target, *args, **kwargs):
            if target == MG_LEGACY_HOME:
                return Response(target, b'', 301, {'location': SCOPE})
            return Response(target, publisher[target], 200, {})

        reused = 0
        with patch('rebuild.listings.range_mg_sweep.OfficialFetch', partial(OfficialFetch, network=network)):
            for damaged in (False, False, False, True):
                self._ready_now(key)
                transition = daily.run_one(self.connection, self.work)
                self.assertEqual(transition['result']['phase'], daily_mg_editions.PHASE)
                if damaged:
                    (self.work / 'bodies' / digest(publisher[site])).write_bytes(b'damaged gallery evidence')
                self._ready_now(key)
                result = daily.run_one(self.connection, self.work)
                progress = result['result']['mg_edition_handoff']
                self.assertEqual((result['state'], progress['state'], progress['gap_count']),
                                 ('incomplete', 'settled', 1))
                reason = progress['gaps'][0]['reason']
                self.assertEqual(reason, 'Retained evidence bytes differ from their digest' if damaged else
                                 'mg_edition_original_gallery_row_unverified')
                reused += progress['reused']
                if damaged:
                    self.assertEqual(progress['reused'], 0)
        self.assertGreater(reused, 0)

    def test_mg_external_handoff_gap_retries_once_and_expires_next_day(self):
        key, root = self._enroll_mg(self.today - timedelta(days=1))
        first, second = [gallery_url(field_tags_tid=uuid4().hex) for _ in range(2)]
        publisher = self._mg_publisher(root, [first, second])
        pdf = 'https://www.mg.gov.br/system/files/media/fixture-opening.pdf'
        title = f'Edital Regional nº 2/{(self.today - timedelta(days=5)).year}'
        publisher[second] = (publisher[second].decode().replace('>document-1</a>', f'>{title}</a>')
                             .replace('</a></div></div>', f'</a></div><a class="file-download" href="{pdf}">PDF</a></div>')
                             .encode())
        downloads = []

        def network(target, *args, **kwargs):
            if target == MG_LEGACY_HOME:
                return Response(target, b'', 301, {'location': SCOPE})
            if target == pdf:
                downloads.append(target)
                return Response(target, b'', 500 if len(downloads) == 1 else 404, {})
            return Response(target, publisher[target], 200, {})

        transport = partial(OfficialFetch, network=network)
        with (patch('rebuild.listings.range_mg_sweep.OfficialFetch', transport),
              patch('rebuild.listings.range_mg_edition_handoff.OfficialFetch', transport)):
            for expected in (2, 3):
                self._ready_now(key)
                transition = daily.run_one(self.connection, self.work)
                results = self._finish_mg_slices(key, transition, None)
                handoff = results[-1]['result']['mg_edition_handoff']
                self.assertEqual((results[-1]['state'], handoff['inspected'], handoff['retry_offsets']),
                                 ('incomplete', 2, []))
                self.assertEqual(handoff['gaps'][-1]['reason'], 'http_404')
                self.assertEqual(len(downloads), expected)

    def test_mg_publication_hint_is_reconsidered_when_the_edition_day_arrives(self):
        key, root = self._enroll_mg(date(2025, 3, 20))
        site = gallery_url(field_tags_tid=uuid4().hex)
        publisher = self._mg_publisher(root, [site])
        publisher[ARCHIVE] = f'<a href="{escape(site)}">EDITAL SGP/FMP Nº 03/2025</a>'.encode()
        pdf = 'https://www.mg.gov.br/system/files/media/fixture-fmp.pdf'
        declaration = (
            'A Presidente da Fundação Municipal Permanente torna pública a abertura das inscrições do',
            'Concurso Público para provimento dos cargos de Analista de Registros Permanentes,',
            'Pesquisador em Economia e Políticas Públicas e Técnico em Atividades de Desenvolvimento',
            'do quadro de pessoal da Fundação Municipal Permanente.',
        )
        publication_id = str(10_000_000_000 + uuid4().int % 90_000_000_000)
        source, retained, _ = mg_fixture(publisher_heading=True, declaration=declaration, publication_id=publication_id)
        lookup, = source['requests']
        bundle = lookup['parent']
        publisher.update({
            source['root_url']: b'<script src="main-APP.js"></script>',
            bundle: b'Jornal/ObterEdicaoPorDataPublicacao Jornal/ObterEdicaoPorId Autenticacao/Autenticar',
            lookup['url']: retained[lookup['sha256']],
            pdf: document(('EDITAL SGP/FMP Nº 03/2025', 'Publicação do Edital 21/03/2025', *declaration)),
        })
        publisher[site] = (publisher[site].decode().replace('>document-0</a>', '>EDITAL SGP/FMP Nº 03/2025</a>')
                           .replace('</a></div></div>', f'</a></div><a class="file-download" href="{pdf}">PDF</a></div>')
                           .encode())
        calls = []

        def network(target, *args, **kwargs):
            calls.append(target)
            if target == MG_LEGACY_HOME:
                return Response(target, b'', 301, {'location': SCOPE})
            return Response(target, publisher[target], 200, {'content-type': 'application/pdf'} if target == pdf else {})

        with patch('rebuild.listings.range_http._one_request', network):
            for gap_count, linked in ((1, 0), (1, 0), (0, 1)):
                self._ready_now(key)
                transition = daily.run_one(self.connection, self.work)
                results = self._finish_mg_slices(key, transition, None)
                handoff = results[-1]['result']['mg_edition_handoff']
                self.assertEqual((handoff['gap_count'], handoff['linked']), (gap_count, linked), handoff)
                if gap_count:
                    self.assertEqual(handoff['gaps'][0]['reason'], 'mg_edition_publication_hint_unverified')
        self.assertEqual((calls.count(pdf), calls.count(lookup['url'])), (3, 1))
        candidate = daily_edition_store.read(self.connection, daily_edition_store.key(
            {'source': 'mg', 'publication_id': publication_id}))
        self.assertEqual(candidate['candidate']['date'], '2025-03-21')

    def test_mg_damaged_retained_roster_settles_without_blocking_following_work(self):
        key, root = self._enroll_mg()
        site = gallery_url()
        publisher = self._mg_publisher(root, [site])

        def network(target, *args, **kwargs):
            if target == MG_LEGACY_HOME:
                return Response(target, b'', 301, {'location': SCOPE})
            if target == site:
                return Response(target, b'', 404, {})
            return Response(target, publisher.get(target, b'[{"id":1}]'), 200, {})

        with patch('rebuild.listings.range_mg_sweep.OfficialFetch', partial(OfficialFetch, network=network)):
            first = daily.run_one(self.connection, self.work)
            self.assertEqual(first['state'], 'pending')
            roster = json.loads((self.work / first['result']['checkpoint_file']).read_bytes())['result']['gallery_roster']
            (self.work / 'bodies' / roster['sha256']).write_bytes(b'changed test evidence')
            self._ready_now(key)
            blocked = daily.run_one(self.connection, self.work)
        self.assertEqual(blocked['state'], 'incomplete')
        self.assertEqual(blocked['result']['mg_gallery_sweep']['gaps'],
                         [{'reason': 'Retained evidence bytes differ from their digest', 'url': ARCHIVE}])
        sibling, _ = self._enroll_range('healthy-after-corrupt')
        result = daily.run_one(self.connection, self.work, range_observer=self._range_observer(network))
        self.assertEqual((result['schedule_key'], result['state']), (sibling, 'complete'))

    def test_claim_restart_fences_stale_settlement_and_preserves_receipt(self):
        key, _ = self._enroll_range('lease')
        first = daily_store.claim(self.connection)
        with connect() as competing:
            self.assertIsNone(daily_store.claim(competing))
            self.assertRaisesRegex(ValueError, 'still holds its lease',
                                   daily_store.set_enabled, competing, key, False)
            self._expire(key)
            self.assertFalse(daily_store.finish(self.connection, first, 'complete', {'old': True}, None))
            second = daily_store.claim(competing)
            self.assertEqual((second.key, second.day), (first.key, first.day))
            self.assertNotEqual(second.token, first.token)
            self.assertTrue(daily_store.finish(competing, second, 'complete', {'current': True}, None))
        self.assertIsNone(daily_store.claim(self.connection))
        self.assertEqual(self.connection.execute('''SELECT state,result FROM public.dentro_iaia_source_recheck_observation
            WHERE schedule_key=%s''', (key,)).fetchone(), ('complete', {'current': True}))

    def test_next_route_runs_while_first_retries_then_round_reuses_run_and_evidence(self):
        first, slow = self._enroll_range('slow', self.today - timedelta(days=1))
        second, ready = self._enroll_range('ready')
        calls = []

        def network(url, *_):
            status = 503 if url == slow and slow not in calls else 200
            calls.append(url)
            return Response(url, b'[{"id":1}]' if status == 200 else b'', status,
                            {'content-type': 'application/json'})

        observer = self._range_observer(network)
        failed = daily.run_one(self.connection, self.work, range_observer=observer)
        self.assertEqual((failed['schedule_key'], failed['state'], failed['result']['states']),
                         (first, 'pending', {'blocked': 1}))
        healthy = daily.run_one(self.connection, self.work, range_observer=observer)
        self.assertEqual((healthy['schedule_key'], healthy['state']), (second, 'complete'))
        self.assertEqual(daily.run_one(self.connection, self.work, range_observer=observer), {'state': 'idle'})
        original = self.work / failed['result']['checkpoint_file']
        blocked = original.read_bytes()
        self._ready_now(first)
        retried = daily.run_one(self.connection, self.work, range_observer=observer)
        self.assertEqual((retried['state'], retried['result']['run_id']), ('complete', failed['result']['run_id']))
        self.assertNotEqual(retried['result']['checkpoint_file'], original.name)
        self.assertEqual(original.read_bytes(), blocked)
        checkpoint = self.work / retried['result']['checkpoint_file']
        receipt = json.loads(checkpoint.read_bytes())
        self.assertEqual((receipt['attempt'], receipt['result']['state']), (2, 'checked'))
        self.assertEqual(calls, [slow, ready, slow])
        self.assertEqual(len(list((self.work / 'bodies').iterdir())), 1)

    def test_paused_routes_stay_idle_and_can_resume(self):
        key, _ = self._enroll_range('pause')
        daily_store.set_enabled(self.connection, key, False)
        self.assertEqual(daily.run_one(self.connection, self.work), {'state': 'idle'})
        daily_store.set_enabled(self.connection, key, True)
        self.assertEqual(daily_store.claim(self.connection).key, key)

    def test_range_still_blocked_after_its_only_retry_advances_due_day(self):
        key, url = self._enroll_range('permanent-gap')
        calls = []

        def network(requested, *_):
            calls.append(requested)
            return Response(requested, b'', 503, {})

        observer = self._range_observer(network)
        first = daily.run_one(self.connection, self.work, range_observer=observer)
        self.assertEqual(first['state'], 'pending')
        self._ready_now(key)
        final = daily.run_one(self.connection, self.work, range_observer=observer)
        self.assertEqual((final['state'], final['result']['states']), ('incomplete', {'blocked': 1}))
        self.assertEqual(daily.run_one(self.connection, self.work, range_observer=observer), {'state': 'idle'})
        self.assertEqual(calls, [url, url])

    def test_reviewed_notice_handoff_waits_for_gazette_retries_and_preserves_healthy_empty_day(self):
        key, _ = self._enroll_range('notice-range', adapter='mg-jornal')
        seen = set()

        def observer(task, window, _bodies, _cache, _deadline):
            root, url, profile, day = task
            state = 'checked' if day in seen else 'blocked'
            seen.add(day)
            return {'root': root, 'root_url': url, 'adapter': profile['adapter'], 'state': state,
                    'day': day.isoformat(), 'window': [stamp.isoformat() for stamp in window],
                    'editions': [], 'requests': [], 'publications': []}

        first = daily.run_one(self.connection, self.work, range_observer=observer, notice_policy=POLICY)
        self.assertEqual(first['state'], 'pending')
        self.assertNotIn('notice_acquisition', first['result'])
        self._ready_now(key)
        result = daily.run_one(self.connection, self.work, range_observer=observer, notice_policy=POLICY)
        self.assertEqual(result['state'], 'complete')
        acquisition = result['result']['notice_acquisition']
        self.assertEqual(acquisition['run_id'], result['result']['run_id'])
        self.assertEqual(acquisition['status'], 'no_scoped_notice')
        self.assertEqual(acquisition['additional_candidates'], 0)
        self.assertEqual(self.connection.execute('''SELECT result->'notice_acquisition'
            FROM public.dentro_iaia_source_recheck_observation WHERE schedule_key=%s''', (key,)).fetchone(),
                         (acquisition,))

    def test_notice_policy_does_not_change_non_gazette_reader(self):
        key, url = self._enroll_range('unrelated-notice-range')

        def network(requested, *_):
            self.assertEqual(requested, url)
            return Response(requested, b'[{"id":1}]', 200, {'content-type': 'application/json'})

        result = daily.run_one(self.connection, self.work, range_observer=self._range_observer(network),
                               notice_policy=POLICY)
        self.assertEqual((result['schedule_key'], result['state']), (key, 'complete'))
        self.assertNotIn('notice_acquisition', result['result'])

    def test_federal_directory_receipt_is_persisted_after_gazette_settlement(self):
        from rebuild.blind.test_handoff_directory import POLICY as directory_policy, ROOT as directory_root
        from rebuild.listings.daily_notice_handoff import advance_federal_directories
        from rebuild.blind.test_handoff import receipt

        key, _ = self._enroll_range('federal-directory', adapter='dou', root='federal-publication-discovery')
        config = {'policy': directory_policy, 'roots': [{
            'url': directory_root, 'lane': 'federal', 'provenance_url': directory_root,
            'provenance_sha256': '0' * 64, 'reason': 'Reviewed directory fixture',
        }]}
        requests = []

        def fetcher(url, *_args, **_options):
            self.assertEqual(url, directory_root)
            requests.append(url)
            return receipt(url, '<p>Official institution directory</p>')

        def observer(task, window, _bodies, _cache, _deadline):
            root, url, profile, day = task
            return {'root': root, 'root_url': url, 'adapter': profile['adapter'], 'state': 'checked',
                    'day': day.isoformat(), 'window': [stamp.isoformat() for stamp in window]}

        acquirer = partial(advance_federal_directories, configuration=config, fetcher=fetcher)
        result = daily.run_one(self.connection, self.work, range_observer=observer, federal_directories=acquirer)
        self.assertEqual((result['schedule_key'], result['state']), (key, 'complete'))
        acquisition = result['result']['institution_acquisition']
        self.assertEqual(acquisition['additional_candidates'], 0)
        self.assertEqual(acquisition['signed_delivery'], {'referrals': 0, 'attempts': [], 'unprocessed': 0})
        self.assertEqual(acquisition['run_id'], result['result']['run_id'])
        self.assertEqual(requests, [directory_root])
        self.assertEqual(self.connection.execute('''SELECT result->'institution_acquisition'
            FROM public.dentro_iaia_source_recheck_observation WHERE schedule_key=%s''', (key,)).fetchone(),
                         (acquisition,))

    def test_revoked_and_expired_authority_cause_no_handoff_network(self):
        revoked, source = self._enroll_handoff()
        revoke(self.connection, source, 'handoff', 1, 'synthetic authorization withdrawal')
        expired, _ = self._enroll_handoff(expired=True, day=self.today - timedelta(days=3))

        def reject(*args, **kwargs):
            self.fail('An unauthorized scheduled handoff attempted network access')

        results = [daily.run_one(self.connection, self.work, handoff_fetcher=reject) for _ in range(2)]
        self.assertEqual({row['schedule_key'] for row in results}, {revoked, expired})
        self.assertTrue(all(row['state'] == 'unavailable' and 'scan_id' not in row['result'] for row in results))

    def test_lost_settlement_replays_completed_scan_and_later_observation_finds_extra(self):
        key, source = self._enroll_handoff(day=self.today - timedelta(days=2))
        calls = []
        with InterruptedSettlement.connect(os.environ['DATABASE_DSN'], autocommit=True,
                password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as worker:
            with self.assertRaisesRegex(ConnectionError, 'settlement interrupted'):
                daily.run_one(worker, self.work, handoff_fetcher=transport(graph(), calls))
        self.assertEqual(calls, [ROOT, EVENT, ROOT + 'a.pdf', ROOT + 'b.pdf'])
        self.assertEqual(daily.run_one(self.connection, self.work), {'state': 'idle'})
        self._expire(key)

        replay_calls = []
        completed = daily.run_one(self.connection, self.work, handoff_fetcher=transport(graph(), replay_calls))
        self.assertEqual(replay_calls, [])
        self.assertEqual((completed['state'], completed['result']['acquired_documents']), ('complete', 2))
        self._ready_now(key)
        unchanged = daily.run_one(self.connection, self.work, handoff_fetcher=transport(graph(), replay_calls))
        self.assertEqual((unchanged['state'], unchanged['result']['acquired_documents']), ('complete', 2))
        self.assertNotEqual(unchanged['result']['scan_id'], completed['result']['scan_id'])
        self._ready_now(key)
        extra = daily.run_one(self.connection, self.work, handoff_fetcher=transport(graph(extra=True), replay_calls))
        self.assertEqual((extra['state'], extra['result']['acquired_documents']), ('complete', 3))
        self.assertNotEqual(extra['result']['scan_id'], completed['result']['scan_id'])
        counts = self.connection.execute('''SELECT first_scan_id,count(*) FROM public.dentro_iaia_listing_edition_version
            WHERE source_key=%s GROUP BY first_scan_id''', (source,)).fetchall()
        self.assertEqual(dict(counts), {completed['result']['scan_id']: 2, extra['result']['scan_id']: 1})
        self.assertEqual(self.connection.execute('''SELECT count(*) FROM public.dentro_iaia_source_recheck_observation
            WHERE schedule_key=%s AND state='complete' ''', (key,)).fetchone(), (3,))
        self.assertEqual(daily.run_one(self.connection, self.work), {'state': 'idle'})
