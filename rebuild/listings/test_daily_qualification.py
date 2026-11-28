"""Exercise the authority boundary between DOU listings and reviewed intake."""
from copy import deepcopy
from datetime import timedelta
from functools import partial
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from rebuild.institutions.source import decode
from rebuild.core.encoding import digest
from rebuild.listings import daily, daily_dou_store as intake, date_range
from rebuild.listings.daily_qualification import _approved_source
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from rebuild.institutions.sync import connect
from rebuild.listings.test_range_dou import READER, ROUTES, listing, publication

ROOT = Path(__file__).resolve().parents[2]
TRF6 = ROOT / 'docs/verification/dentro-rebuild/evidence/c41-event-route/diary-opening.bin'
POLICY = ROOT / 'rebuild/catalog/trf6_opening_policy.json'


class ExactIssueTests(unittest.TestCase):
    def setUp(self):
        self.policy = decode(POLICY.read_bytes())
        self.raw = TRF6.read_bytes()
        reader = self.policy['reader']
        self.publication = {'date': reader['publication_date'], 'title': reader['required_text'][0],
                            'issuer': 'Poder Judiciário/Tribunal Regional Federal da 6ª Região'}
        self.checksum = digest(self.raw)
        url = reader['source_url']
        self.attachment = {'page': reader['page'], 'receipt': {
            'sha256': self.checksum, 'requested_url': url, 'url': url, 'hops': [{'url': url, 'status': 200}],
            'content_type': 'application/pdf', 'retrieved_at': '2026-11-18T00:00:00+00:00'}}

    def test_supported_dou_policy_binds_real_print_and_exact_issuer_segment(self):
        self.assertIn('TRIBUNAL REGIONAL FEDERAL DA 6ª REGIÃO',
                      _approved_source(self.policy, self.publication, self.attachment, self.checksum, self.raw))

    def test_wrong_role_of_umbrella_or_fractional_name_does_not_match(self):
        for issuer in ('Poder Judiciário/Tribunal Regional Federal da 1ª Região',
                       'Fake Tribunal Regional Federal da 6ª Região',
                       'Tribunal Regional Federal da 6ª Região/Tribunal Regional Federal da 6ª Região'):
            with self.subTest(issuer=issuer), self.assertRaisesRegex(ValueError, 'Reviewed issuer'):
                _approved_source(self.policy, dict(self.publication, issuer=issuer),
                                 self.attachment, self.checksum, self.raw)
        wrong = deepcopy(self.policy)
        wrong['reader']['issuing_authority'] = 'Poder Judiciário'
        with self.assertRaisesRegex(ValueError, 'Reviewed issuer'):
            _approved_source(wrong, self.publication, self.attachment, self.checksum, self.raw)

    def test_retained_digest_and_complete_heading_are_required(self):
        cases = [(dict(self.publication, title='EDITAL Nº 1'), self.raw),
                 (self.publication, self.raw + b'changed')]
        for listed, body in cases:
            with self.subTest(listed=listed, size=len(body)), self.assertRaises(ValueError):
                _approved_source(self.policy, listed, self.attachment, self.checksum, body)


@unittest.skipUnless(os.environ.get('DATABASE_DSN'), 'isolated PostgreSQL candidate required')
class SettledIntakeTests(unittest.TestCase):
    def setUp(self):
        self.connection = self.enterContext(connect())
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.today = self.connection.execute(
            "SELECT (clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date").fetchone()[0]
        self.root = 'daily-dou-test-' + uuid4().hex
        self.publication_id = str(uuid4().int)[:20]
        roots = self.work / 'roots.json'
        roots.write_text(json.dumps({'roots': [{'id': self.root, 'branch': 'publisher',
            'kind': 'publication_discovery_service', 'scope': 'federal', 'url': READER}]}))
        profiles = self.work / 'profiles.json'
        profiles.write_text(json.dumps({'version': 1, 'profiles': {
            self.root: {'adapter': 'dou', 'hosts': ['www.in.gov.br']}}}))
        self.key = daily.enroll_range(self.connection, roots, profiles, self.root, self.today - timedelta(days=1), 2)
        self.addCleanup(self._clear_schedule)
        self.publication_day = self.today - timedelta(days=2)

    def _clear_schedule(self):
        with self.connection.transaction():
            for table in ('daily_dou_intake', 'daily_dou_read', 'source_recheck_observation', 'source_recheck_schedule'):
                self.connection.execute(f'DELETE FROM public.dentro_iaia_{table} WHERE schedule_key=%s', (self.key,))
            self.connection.execute('DELETE FROM public.dentro_iaia_date_range_checkpoint WHERE root_id=%s', (self.root,))

    def _observe(self, *, title='Edital nº 1', duplicate=False, kind='Edital de Concurso Público'):
        flags = {'DO1E': duplicate}

        def network(url, *_):
            parsed = urlsplit(url)
            query = parse_qs(parsed.query)
            if url == READER:
                raw, medium = ROUTES, 'text/html'
            elif parsed.path.endswith('getTags'):
                raw, medium = json.dumps({'serializable': {'jsonObject': flags}}), 'application/json'
            else:
                day = query['data'][0]
                section = query['secao'][0].upper()
                entries = []
                if (section == 'DO3' or (duplicate and section == 'DO1E')) and day == self.publication_day.strftime('%d-%m-%Y'):
                    entry = publication(section, f'edital-{self.publication_id}', '77')
                    entry.update(title=title, pubDate=self.publication_day.strftime('%d/%m/%Y'),
                                 artType=kind)
                    entries = [entry]
                raw, medium = ROUTES.split('<script id="params"', 1)[0] + listing(
                    section, flags, entries, date_value=day), 'text/html'
            return Response(url, raw.encode(), 200, {'content-type': medium})

        self.connection.execute('''UPDATE public.dentro_iaia_source_recheck_schedule
            SET available_at=clock_timestamp()-interval '1 second' WHERE schedule_key=%s''', (self.key,))
        return daily.run_one(self.connection, self.work,
                             range_observer=partial(date_range.observe, fetch_class=partial(OfficialFetch, network=network)))

    def _row(self):
        return self.connection.execute('''SELECT run_id,checkpoint_sha256,state,conflict_at
            FROM public.dentro_iaia_daily_dou_intake WHERE publication_id=%s''', (self.publication_id,)).fetchone()

    def test_scheduled_overlap_keeps_first_checkpoint_and_expired_lease_cannot_write(self):
        first = self._observe()
        self.assertEqual(first['state'], 'complete')
        discovery = intake.discover(self.connection)
        self.assertEqual((discovery['schedule_key'], discovery['listings']), (self.key, 1))
        original = self._row()
        self.assertEqual(original[0], first['result']['run_id'])
        replay = self._observe()
        self.assertNotEqual(replay['result']['run_id'], first['result']['run_id'])
        self.assertEqual(intake.discover(self.connection)['listings'], 1)
        self.assertEqual(self._row(), original)
        lost = intake.claim(self.connection)
        self.connection.execute('''UPDATE public.dentro_iaia_daily_dou_intake
            SET leased_until=clock_timestamp()-interval '1 second' WHERE publication_id=%s''', (self.publication_id,))
        self.assertEqual(intake.finish(self.connection, lost, error='stale failure'), 'lease_lost')
        work = intake.claim(self.connection)
        self.assertNotEqual(work['token'], lost['token'])
        self.assertEqual(intake.checkpoint(self.connection, work)['day'], self.publication_day.isoformat())

    def test_changed_pub_identity_fences_work_without_overwriting_receipt(self):
        self.assertEqual(self._observe()['state'], 'complete')
        intake.discover(self.connection)
        first = self._row()
        work = intake.claim(self.connection)
        self.assertEqual(self._observe(title='Edital nº 2')['state'], 'complete')
        intake.discover(self.connection)
        self.assertEqual(self._row()[:3], first[:3])
        self.assertIsNotNone(self._row()[3])
        self.assertEqual(intake.finish(self.connection, work, error='must not replace'), 'lease_lost')
        self.assertIsNone(intake.claim(self.connection))

    def test_publisher_reclassification_fences_previously_supported_id(self):
        self.assertEqual(self._observe()['state'], 'complete')
        intake.discover(self.connection)
        first = self._row()
        self.assertEqual(self._observe(kind='Resultado de Julgamento')['state'], 'complete')
        self.assertEqual(intake.discover(self.connection)['listings'], 0)
        self.assertEqual(self._row()[:3], first[:3])
        self.assertIsNotNone(self._row()[3])
        self.assertIsNone(intake.claim(self.connection))

    def test_pending_retry_is_withheld_and_ambiguous_occurrence_is_conflicted(self):
        pending = self._observe(duplicate=True)
        self.assertEqual(pending['state'], 'pending')
        self.assertIsNone(intake.discover(self.connection))
        self.assertEqual(self._observe(duplicate=True)['state'], 'incomplete')
        self.assertEqual(intake.discover(self.connection)['listings'], 1)
        self.assertIsNotNone(self._row()[3])
        self.assertIsNone(intake.claim(self.connection))


if __name__ == '__main__':
    unittest.main()
