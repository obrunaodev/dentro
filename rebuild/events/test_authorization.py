"""Replay official authorization evidence and exercise PostgreSQL fault paths under rollback."""
from copy import deepcopy
from datetime import datetime, timedelta
import logging
from pathlib import Path
import unittest
from uuid import uuid4

from rebuild.events.authorization import assess, _qualify
from rebuild.events.authorization_route import acquire, replay
from rebuild.events.authorization_store import current_check
from rebuild.events.runner import retained
from rebuild.events.store import _store_check
from rebuild.institutions.source import decode
from rebuild.core.encoding import digest
from rebuild.institutions.sync import connect

ROOT = Path(__file__).resolve().parents[2]
POLICY = decode((ROOT / 'rebuild/events/receita_authorization_policy.json').read_bytes())
CAPTURES, FAILURES, ATTEMPT = retained(ROOT / 'docs/verification/dentro-rebuild/evidence/c44-authorization/capture', POLICY)
logging.getLogger('pypdf').setLevel(logging.ERROR)


def rewritten(capture, before, after):
    raw = capture['raw'].replace(before.encode(), after.encode())
    if raw == capture['raw']:
        raise ValueError('Synthetic fault did not change the official fixture')
    return {**capture, 'raw': raw, 'sha256': digest(raw)}


class AuthorizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records, cls.pages, gaps = replay(POLICY, CAPTURES)
        if gaps:
            raise AssertionError(gaps)

    def test_directory_to_exact_dou_and_employer_with_no_banca(self):
        result = assess(POLICY, CAPTURES, FAILURES, ATTEMPT)
        self.assertEqual((result['state'], result['gaps'], len(result['observations'])), ('qualified', [], 14))
        self.assertFalse(result['active_admission'])
        self.assertIsNone(result['continuous_range'])
        facts = result['authorization']
        self.assertNotEqual(facts['beneficiary'], result['issuer'])
        self.assertEqual((facts['page'], facts['act_date'], facts['effective_date']), (11, '2026-07-03', '2026-07-03'))
        self.assertEqual([r['vacancies'] for r in facts['roles']], [116, 30])
        self.assertEqual(facts['total_vacancies_authorized'], 146)
        self.assertEqual((facts['banca_at_issuance'], facts['current_banca']), ('not_named_in_act', 'unknown'))
        for key in ('banca', 'banca_route', 'career_group_eligibility', 'workplace_ufs'):
            self.assertIsNone(facts[key])
        self.assertEqual([r['publication_date'] for r in facts['reviewed_follow_up']], ['2026-09-28', '2026-11-09'])

    def test_dynamic_link_move_inside_reviewed_source_scope(self):
        captures = dict(CAPTURES)
        old = captures['release']['url']
        new = old + '-republicacao'
        captures['archive-next'] = rewritten(captures['archive-next'], old, new)
        captures['release'] = {**captures['release'], 'requested_url': new, 'url': new, 'hops': [{'url': new, 'status': 200}]}
        sources = {r['url']: r for r in captures.values()}
        visited = []
        def transport(url, allowed, deadline, *, max_bytes):
            self.assertEqual(allowed, [url])
            self.assertLessEqual(len(sources[url]['raw']), max_bytes)
            visited.append(url)
            return sources[url]
        actual, gaps = acquire(POLICY, fetcher=transport)
        self.assertEqual((gaps, set(visited)), ([], set(sources)))
        self.assertNotIn(old, visited)
        self.assertEqual(assess(POLICY, actual, gaps, ATTEMPT)['state'], 'qualified')

    def test_untrusted_destination_is_never_requested(self):
        root = CAPTURES['directory']
        altered = rewritten(root, 'http://www.gov.br/fazenda/pt-br/', 'https://foreign.example.org/fazenda/pt-br/')
        sources = {r['url']: r for r in CAPTURES.values()}
        sources[root['url']] = altered
        requested = []
        def transport(url, allowed, deadline, *, max_bytes):
            requested.append(url)
            return sources[url]
        captures, gaps = acquire(POLICY, fetcher=transport)
        self.assertTrue(gaps)
        self.assertNotIn('finance', captures)
        self.assertNotIn(CAPTURES['employer']['url'], requested)
        self.assertFalse(any('foreign.example.org' in u for u in requested))

    def test_new_award_alongside_pending_text_invalidates_complete_review(self):
        for key, old in [('procurement', 'fase de pesquisa de mercado.'), ('governance', 'Concurso Público da Carreira Tributária'),
                         ('notices', 'sobre o Concurso Público'), ('event', 'Nesta página serão publicadas')]:
            with self.subTest(source=key):
                # The listing title is outside the reviewed region. Change a listed card there.
                marker = 'Receita Federal aperfeiçoa documento' if key == 'notices' else old
                changed = rewritten(CAPTURES[key], marker, marker + ' Nova informação: Fundação Exemplo contratada.')
                outcome = assess(POLICY, {**CAPTURES, key: changed}, [], ATTEMPT)
                self.assertEqual(outcome['state'], 'unresolved')
                self.assertIsNone(outcome['authorization'])

    def test_sibling_act_on_same_page_and_role_count_exchange(self):
        for change in ('identifier', 'beneficiary', 'counts', 'omitted_annex', 'review'):
            policy = deepcopy(POLICY)
            act = policy['authorization']
            if change == 'identifier':
                act['identifier'] = 'PORTARIA MGI Nº 5.508'
            elif change == 'beneficiary':
                act['beneficiary'] = 'Banco Central do Brasil'
            elif change == 'counts':
                act['roles'][0]['vacancies'], act['roles'][1]['vacancies'] = 30, 116
            elif change == 'omitted_annex':
                act['next_heading'] = 'ESTHER DWECK ANEXO'
            else:
                del act['banca_review']
            with self.subTest(change=change), self.assertRaises((ValueError, KeyError)):
                _qualify(policy, self.records, self.pages)

    def test_unchanged_notice_caption_cannot_substitute_another_document(self):
        capture = CAPTURES['notices']
        bad = rewritten(capture, CAPTURES['governance']['url'], 'https://foreign.example.org/notice')
        result = assess(POLICY, {**CAPTURES, 'notices': bad}, [], ATTEMPT)
        self.assertEqual(result['state'], 'unresolved')
        self.assertIsNone(result['authorization'])

    def test_authorization_can_stand_alone_without_a_later_status(self):
        policy = deepcopy(POLICY)
        del policy['follow_up']
        for key in ('governance', 'procurement', 'notices'):
            del policy['html_reviews'][key]
            del policy['documents'][key]
        captures = {k: v for k, v in CAPTURES.items() if k in policy['documents']}
        result = assess(policy, captures, [], ATTEMPT)
        self.assertEqual(result['state'], 'qualified')
        self.assertEqual(result['authorization']['external_banca_in_reviewed_sources'], 'unassessed_after_issuance')
        self.assertIsNone(result['authorization']['last_notice_publication_date'])

    def test_wrong_origin_missing_page_and_mix_of_capture_dates_withhold(self):
        for key, field, value in [('diary', 'sha256', '0' * 64), ('diary', 'url', CAPTURES['viewer']['url']),
                                  ('event', 'retrieved_at', '2026-09-28T12:00:00+00:00')]:
            with self.subTest(field=field):
                outcome = assess(POLICY, {**CAPTURES, key: {**CAPTURES[key], field: value}}, [], ATTEMPT)
                self.assertEqual(outcome['state'], 'unresolved')
                self.assertIsNone(outcome['authorization'])
        self.assertEqual(assess(POLICY, {}, [], ATTEMPT)['state'], 'unresolved')


class AuthorizationDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = connect()
        cls.addClassCleanup(cls.conn.close)
        cls.valid = assess(POLICY, CAPTURES, [], ATTEMPT)
        cls.failed = assess(POLICY, {}, [], ATTEMPT)

    def setUp(self):
        self.policy = {**POLICY, 'route_key': 'c44-test-' + uuid4().hex}
        self.scope = self.conn.transaction(force_rollback=True)
        self.scope.__enter__()
        self.addCleanup(self.scope.__exit__, None, None, None)

    def save(self, source, offset=0):
        # Model ordered clock values for the PostgreSQL fence only. The parser separately
        # exercises the archived real transport timestamps and mixed-date rejection.
        result = deepcopy(source)
        result['route_key'] = self.policy['route_key']
        result['attempt'] = {k: (datetime.fromisoformat(v) + timedelta(seconds=offset)).isoformat()
                             for k, v in source['attempt'].items()}
        return _store_check(self.conn, self.policy, CAPTURES, result)

    def test_idempotent_replay_and_atomic_origin_count(self):
        first = self.save(self.valid)
        second = self.save(self.valid)
        self.assertEqual(first['check_id'], second['check_id'])
        row = self.conn.execute('''SELECT count(*) FROM public.dentro_iaia_event_route_source
                                   WHERE check_id=%s''', (first['check_id'],)).fetchone()
        self.assertEqual(row, (14,))
        self.assertEqual(current_check(self.conn, self.policy)['check_id'], first['check_id'])

    def test_earlier_failure_cannot_lower_the_watermark(self):
        newest = self.save(self.valid, 3)
        for source, offset in [(self.failed, 1), (self.valid, 2)]:
            with self.assertRaisesRegex(ValueError, 'Stale authorization'):
                self.save(source, offset)
        self.assertEqual(current_check(self.conn, self.policy)['check_id'], newest['check_id'])

    def test_distinct_total_outages_and_same_time_failure_take_precedence(self):
        before = self.save(self.failed, 1)
        self.save(self.valid, 2)
        after = self.save(self.failed, 2)
        self.assertNotEqual(before['check_id'], after['check_id'])
        self.save(self.valid, 2)
        latest = current_check(self.conn, self.policy)
        self.assertEqual((latest['check_id'], latest['state']), (after['check_id'], 'unresolved'))
        self.assertEqual(self.save(self.failed, 2)['check_id'], after['check_id'])
        alternate = {**self.valid, 'review_note': 'same timestamp, previously unseen different check'}
        with self.assertRaisesRegex(ValueError, 'Stale authorization'):
            self.save(alternate, 2)

    def test_policy_change_and_removed_origin_are_withheld(self):
        check = self.save(self.valid)['check_id']
        changed = deepcopy(self.policy)
        changed['authorization']['beneficiary'] = 'Banco Central do Brasil'
        self.assertEqual(current_check(self.conn, changed)['state'], 'withheld')
        self.conn.execute('DELETE FROM public.dentro_iaia_event_route_source WHERE check_id=%s AND source_key=%s', (check, 'diary'))
        self.assertEqual(current_check(self.conn, self.policy)['state'], 'withheld')
        self.save(self.valid)
        self.assertEqual(current_check(self.conn, self.policy)['state'], 'withheld')

    def test_late_corrupt_body_rolls_back_the_new_check_and_all_edges(self):
        receipt = CAPTURES['diary']
        self.conn.execute('''INSERT INTO public.dentro_iaia_institution_document(document_digest,raw_body)
            VALUES (%s,%s) ON CONFLICT(document_digest) DO UPDATE SET raw_body=excluded.raw_body''',
            (receipt['sha256'], b'synthetic corrupt body'))
        with self.assertRaisesRegex(ValueError, 'Stored authorization body'), self.conn.transaction():
            self.save(self.valid)
        self.assertEqual(current_check(self.conn, self.policy)['state'], 'unqualified')
