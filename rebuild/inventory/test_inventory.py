"""Operator-report regressions on the isolated PG16 C1–C4 evidence, using rollback-only faults."""
from copy import deepcopy
import unittest
import psycopg
from psycopg.types.json import Jsonb
from rebuild.institutions.source import canonical, digest
from rebuild.inventory.config import ROOT, denominator, policy_file
from rebuild.inventory.qualifications import event_check, municipal_issues
from rebuild.inventory.report import _authorization_gate, records, snapshot_records
from rebuild.inventory.sources import directories, geography_rows, seeds
from rebuild.institutions.sync import connect

FED = 'federal_workplaces'
STATE = 'state_institutions'
CITY = 'municipal_institutions'
BH = 'ibge:locality:3106200'
MG = 'ibge:uf:31'
MUNI = policy_file('publishers', 'municipal_policy.json')
TRIB = policy_file('publishers', 'tribunal_policy.json')
EVENT = policy_file('events', 'trf6_policy.json')


class InventoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = connect()
        cls.addClassCleanup(cls.conn.close)
        cls.sample = list(records(cls.conn))

    def _items(self, kind):
        return [r for r in self.sample if r['record'] == kind]

    def _summary(self):
        return next(snapshot_records(self.conn, 'summary', 200))

    def test_readonly_snapshot_no_answer_key_or_pdf_mount(self):
        stream = records(self.conn, 'summary')
        self.assertEqual(next(stream)['record'], 'summary')
        self.assertEqual(self.conn.execute('SHOW transaction_read_only').fetchone(), ('on',))
        self.assertEqual(self.conn.execute('SHOW transaction_isolation').fetchone(), ('repeatable read',))
        with self.assertRaises(psycopg.errors.ReadOnlySqlTransaction), self.conn.transaction():
            self.conn.execute('UPDATE public.dentro_iaia_geography SET name=name WHERE false')
        stream.close()
        self.assertFalse((ROOT / 'docs/verification/dentro-rebuild').exists())

    def test_historical_blind_measurement_does_not_claim_current_period_coverage(self):
        summary = self.sample[0]
        archived = summary['historical_blind_acquisition']
        self.assertEqual(archived['state'], 'sealed_historical_partial_measurement')
        self.assertEqual(archived['publications'], {'expected': 38, 'found': 29, 'missed': 9})
        self.assertEqual((archived['requests'], archived['response_body_bytes']), (498, 148590591))
        self.assertFalse(archived['frozen_scorer']['all_decidable_pass'])
        self.assertIsNone(archived['unrelated_downloads'])
        self.assertIsNone(archived['unrelated_response_body_bytes'])
        self.assertEqual(archived['confirmed_unrelated_individual_downloads_min'], 2)
        self.assertEqual(archived['confirmed_unrelated_response_body_bytes_min'], 167821)
        self.assertTrue(all(pilot['complete_blind_week'] == denominator(1, 0) for pilot in summary['pilots']))

    def test_every_territory_exactly_once_across_keyset_page_sizes(self):
        expected = [r['geography_id'] for r in self._items('territory')]
        self.assertEqual(len(expected), len(set(expected)))
        for size in (43, 199):
            with self.subTest(page_size=size), self.conn.transaction():
                self.assertEqual(expected, [r['geography_id'] for r in geography_rows(self.conn, size)])
        counts = self.sample[0]['national_geography']
        self.assertEqual(counts['territories'], denominator(5603, 5603))
        self.assertEqual(self.sample[-1]['levels'], {'region': 5, 'uf': 27, 'locality': 5571})
        self.assertEqual(counts['kinds']['municipality'], 5569)
        self.assertEqual(counts['kinds']['state'], 26)
        self.assertEqual(counts['with_any_current_scoped_directory'],
                         {'uf': denominator(27, 1), 'municipality': denominator(5569, 1)})

    def test_unknown_inventory_and_inapplicable_governments(self):
        territories = {r['geography_id']: r for r in self._items('territory')}
        for geo, kind in [('ibge:locality:5300108', 'federal_district_locality'), ('ibge:locality:2605459', 'state_district')]:
            row = territories[geo]
            self.assertEqual((row['kind'], row['inapplicable']), (kind, ['municipal_government']))
            self.assertEqual(row['source_inventory']['observed_provider_keys'], denominator(None, 0))
        self.assertEqual(territories['ibge:locality:5101837']['kind'], 'municipality')
        self.assertEqual(territories[BH]['inapplicable'], ['municipal_judiciary'])
        self.assertEqual(territories['ibge:uf:53']['kind'], 'federal_district')
        self.assertEqual(territories[MG]['statistical_localities'], 853)
        self.assertEqual(territories[MG]['municipalities_with_any_current_scoped_directory'], denominator(853, 1))
        self.assertEqual(territories['ibge:uf:53']['municipalities_with_any_current_scoped_directory'], denominator(0, 0))
        self.assertEqual({r['institution_inventory_state'] for r in territories.values()}, {'unknown_inventory'})

    def test_source_keys_and_multilabel_types_do_not_invent_an_employer_roll(self):
        seed_rows, memberships = self._items('seed'), self._items('membership')
        seed_ids = {r['institution_id'] for r in seed_rows}
        membership_ids = {r['institution_id'] for r in memberships}
        self.assertEqual((len(seed_ids), len(memberships), len(seed_ids & membership_ids)), (11, 153, 2))
        inventory = self.sample[0]['source_inventory']
        self.assertEqual(inventory['observed_provider_keys'], denominator(None, 162))
        self.assertEqual(inventory['publisher_proof_for_observed_keys'], denominator(162, 4))
        self.assertEqual(inventory['verified_publication_issuer_keys'], 3)
        trf = next(r for r in memberships if r['scope_key'] == 'cnj-federal-regional-courts' and r['state'] == 'verified')
        self.assertNotEqual(trf['institution_id'], trf['profile_seed_reference']['institution_id'])
        self.assertEqual(trf['publisher_issuer_key'], TRIB['institution']['institution_id'])
        types = self.sample[0]['institution_types']
        self.assertEqual(types['company']['directory_memberships']['candidate'], 19)
        self.assertTrue(any({'company', 'indirect_employer'} <= set(r['families']) for r in memberships))

    def test_bh_shared_host_and_missing_directory_rows_are_independent(self):
        directory = next(d for d in self._items('directory') if d['key'] == 'bh-structure')
        families = directory['families']
        for family in ('legislative_house', 'prefeitura'):
            self.assertEqual(families[family]['inventory_state'], 'missing')
            self.assertEqual(len(families[family]['comparison_seeds']), 1)
        self.assertEqual(families['court']['inventory_state'], 'inapplicable')
        self.assertEqual(families['accounts_court']['inventory_state'], 'unknown_inventory')
        self.assertEqual(families['company']['last_observed_unresolved_subtype_count'], 5)
        acts = [r for r in self._items('publisher_act') if r['cohort'] == CITY]
        self.assertEqual(len({r['publisher_url'] for r in acts}), 1)
        self.assertEqual({(r['act_id'], r['edition'], r['page']) for r in acts}, {('494237', 7807, 11), ('493974', 7803, 55)})
        seed = next(r for r in self._items('seed') if r['discovery_status'] == 'site_owner_candidate')
        smfa = next(r for r in acts if r['act_id'] == '494237')
        self.assertEqual(seed['institution_id'], smfa['act_seed_key'])
        self.assertNotEqual(seed['institution_id'], smfa['issuer_key'])
        self.assertEqual(seed['state'], 'candidate')
        self.assertEqual({m['state'] for m in self._items('membership') if 'company' in m['families']}, {'candidate'})

    def test_ownership_workplace_and_open_world_pilot_denominators(self):
        pilots = {r['cohort']: r for r in self.sample[0]['pilots']}
        self.assertEqual(pilots[FED]['required_workplace_ufs'], [MG, 'ibge:uf:53'])
        self.assertIsNone(pilots[FED]['jurisdiction'])
        self.assertEqual(pilots[FED]['source_inventory']['current_directory_memberships'], 6)
        self.assertEqual(pilots[STATE]['source_inventory']['current_directory_memberships'], 96)
        self.assertEqual(pilots[STATE]['configured_exact_issue_pages'], denominator(0, 0))
        self.assertEqual(pilots[CITY]['configured_exact_issue_pages'], denominator(2, 2))
        mg = next(r for r in self._items('territory') if r['geography_id'] == MG)
        self.assertIn(TRIB['institution']['institution_id'], mg['other_ownership_jurisdiction_seeds'])
        self.assertEqual(mg['source_inventory']['verified_publication_issuer_keys'], 0)
        for row in pilots.values():
            self.assertEqual(row['complete_blind_week'], denominator(1, 0))
            self.assertEqual(row['complete_four_year_window'], denominator(1, 0))
            self.assertIsNone(row['missed_items'])
            self.assertIsNone(row['unrelated_downloads'])
            self.assertIsNone(row['admitted_concursos'])
        self.assertEqual(self.sample[0]['blind_week']['start_inclusive'], '2026-11-09T00:00:00-03:00')

    def test_unnamed_banca_meets_one_route_requirement_without_catalog_admission(self):
        self.assertEqual(self.sample[0]['format_version'], 2)
        examples = self._items('authorization_check')
        self.assertEqual(len(examples), 1)
        example, = examples
        self.assertEqual((example['cohort'], example['qualification_kind'], example['state']),
                         (FED, 'authorization_without_banca', 'qualified'))
        self.assertIs(example['active_admission'], False)
        self.assertEqual(self.sample[0]['authorization_without_banca'],
                         {'state': 'verified', 'required_route_example': denominator(1, 1),
                          'verified_route_keys': [example['route_key']]})
        fed = next(p for p in self.sample[0]['pilots'] if p['cohort'] == FED)
        self.assertEqual(fed['configured_event_checks'], denominator(2, 2))
        self.assertIsNone(fed['admitted_concursos'])

    def test_authorization_missing_evidence_differs_from_never_checked(self):
        example, = self._items('authorization_check')
        with self.conn.transaction(force_rollback=True):
            removed = self.conn.execute('''DELETE FROM public.dentro_iaia_event_route_source
                WHERE check_id=%s AND source_key=(SELECT min(source_key) FROM public.dentro_iaia_event_route_source
                WHERE check_id=%s)''', (example['check_id'], example['check_id']))
            self.assertEqual(removed.rowcount, 1)
            gate = self._summary()['authorization_without_banca']
            self.assertEqual(gate, {'state': 'unresolved', 'required_route_example': denominator(1, 0),
                                    'verified_route_keys': []})
            self.conn.execute('UPDATE public.dentro_iaia_event_route_check SET route_key=%s WHERE route_key=%s',
                              ('c4-inventory-hidden-example', example['route_key']))
            self.assertEqual(self._summary()['authorization_without_banca']['state'], 'untested')

    def test_bare_authorization_does_not_prove_later_organizer_status(self):
        example, = self._items('authorization_check')
        act_only = {**example, 'authorization': {**example['authorization'],
                    'external_banca_in_reviewed_sources': 'unassessed_after_issuance'}}
        self.assertEqual(_authorization_gate([act_only])['state'], 'unresolved')
        self.assertEqual(_authorization_gate([act_only, example, example])['required_route_example'], denominator(1, 1))

    def test_historical_two_route_checks_one_script_attachment_no_browser(self):
        events = self._items('event_check')
        self.assertEqual(len(events), 2)
        self.assertEqual({r['lifecycle'] for r in events}, {'historical_closed'})
        for r in events:
            self.assertFalse(r['active_admission'])
            self.assertEqual(r['source_observations'], denominator(9, 9))
            self.assertTrue(any(edge['cross_domain'] for edge in r['authority_edges']))
            self.assertIn('date_conflict', r['act_correspondence'])
            self.assertIsNone(r['continuous_range'])
        js = next(r['script_reader'] for r in events if 'script_reader' in r)
        self.assertEqual(js['listed_attachments'], denominator(24, 1))
        self.assertFalse(js['browser_rendered'])
        self.assertFalse(js['javascript_executed'])

    def test_equal_timestamp_failed_directory_withholds_only_dependent_scope(self):
        for key, cohort, expected_readers in [('bh-structure', CITY, 1), ('cnj-federal-regional-courts', FED, 0)]:
            with self.subTest(scope=key), self.conn.transaction(force_rollback=True):
                # Explicit key keeps PG identity sequences unchanged even after the rollback.
                self.conn.execute('''INSERT INTO public.dentro_iaia_directory_check
                    (check_id,scope_key,policy_digest,metadata,started_at,retrieved_at,outcome,issue)
                    OVERRIDING SYSTEM VALUE SELECT (SELECT max(check_id)+1 FROM public.dentro_iaia_directory_check),
                    scope_key,policy_digest,metadata,started_at,retrieved_at,'unresolved','C4.3 rollback-only probe'
                    FROM public.dentro_iaia_directory_check WHERE scope_key=%s ORDER BY retrieved_at DESC,check_id DESC LIMIT 1''', (key,))
                summary = self._summary()
                self.assertEqual(summary['configured_directory_checks'], denominator(4, 3))
                pilot = next(p for p in summary['pilots'] if p['cohort'] == cohort)
                self.assertEqual(pilot['current_directory_checks'], denominator(1, 0))
                self.assertEqual(pilot['source_inventory']['current_directory_memberships'], 0)
                self.assertEqual(pilot['configured_exact_issue_pages']['observed'], expected_readers)
                details, _ = directories(self.conn)
                self.assertGreater(details[key]['last_observed_row_count'], 0)
                self.assertGreater(details[key]['last_observed_check']['check_id'], 0)
                if cohort == FED:
                    self.assertEqual(pilot['configured_event_checks'], denominator(2, 0))

    def test_superseded_publisher_policy_cannot_resurrect_an_older_page(self):
        with self.conn.transaction(force_rollback=True):
            self.conn.execute('''INSERT INTO public.dentro_iaia_publisher_relationship
                SELECT (jsonb_populate_record(NULL::public.dentro_iaia_publisher_relationship, to_jsonb(r) ||
                 jsonb_build_object('relationship_id',repeat('a',64),'reviewed_policy_digest',repeat('b',64),
                    'created_at',r.created_at+interval '1 second'))).*
                FROM public.dentro_iaia_publisher_relationship r WHERE institution_id=%s''', (TRIB['institution']['institution_id'],))
            pilot = next(r for r in self._summary()['pilots'] if r['cohort'] == FED)
            self.assertEqual(pilot['configured_publisher_acts'], denominator(1, 0))
            self.assertEqual(pilot['configured_exact_issue_pages'], denominator(1, 0))
            self.assertEqual(pilot['configured_event_checks'], denominator(2, 0))

    def test_revoked_exact_page_preserves_separate_authority(self):
        with self.conn.transaction(force_rollback=True):
            self.conn.execute('''UPDATE public.dentro_iaia_reader_qualification SET page=page+1 WHERE qualification_id=%s''',
                              (EVENT['diary_qualification_id'],))
            fed = next(r for r in self._summary()['pilots'] if r['cohort'] == FED)
            self.assertEqual(fed['configured_publisher_acts'], denominator(1, 1))
            self.assertEqual(fed['configured_exact_issue_pages'], denominator(1, 0))
            self.assertEqual(fed['configured_event_checks'], denominator(2, 0))

    def test_revoked_municipal_page_or_act_cannot_borrow_sibling_proof(self):
        page = next(i for i in self._items('publisher_act') if i.get('act_id') == '494237')
        for relation, predicate, args, expected_acts in [
                ('page_proof', 'proof_id=%s', (page['proof_id'],), 2),
                ('act_reader', 'observation_id=%s', (page['observation_id'],), 1)]:
            with self.subTest(relation=relation), self.conn.transaction(force_rollback=True):
                from psycopg import sql
                query = sql.SQL('UPDATE {} SET source_digest=%s WHERE {}').format(
                    sql.Identifier('public', 'dentro_iaia_municipal_' + relation), sql.SQL(predicate))
                self.conn.execute(query, (page['page_digest'], *args))
                pilot = next(r for r in self._summary()['pilots'] if r['cohort'] == CITY)
                self.assertEqual(pilot['configured_publisher_acts'], denominator(2, expected_acts))
                self.assertEqual(pilot['configured_exact_issue_pages'], denominator(2, 1))

    def test_configured_act_denominator_and_source_policy_change(self):
        policy = deepcopy(MUNI)
        policy['publisher']['observed_institutions'][0]['acts'].append('999999')
        with self.conn.transaction(force_rollback=True):
            scopes, members = directories(self.conn)
            _, seed_rows = seeds(self.conn)
            result = list(municipal_issues(self.conn, policy, scopes, {r['institution_id']: r for r in seed_rows if r['current']},
                                           {(r['scope_key'], r['institution_id']): r for r in members}))
        self.assertEqual(len(result), 3)
        self.assertEqual({r['reader_state'] for r in result}, {'unqualified'})

    def test_legacy_and_new_municipal_proof_ids_require_the_exact_bound_page(self):
        page = next(i for i in self._items('publisher_act') if i.get('act_id') == '493974')
        material = {'observation_id': page['observation_id'], 'policy_digest': digest(canonical(MUNI)),
                    'edition_pdf_digest': page['edition_digest'], 'page_digest': page['page_digest'], 'page': page['page']}
        self.assertEqual(page['proof_id'], digest(canonical(material)))
        new_id = digest(canonical({**material, 'source_digest': page['source_digest']}))
        with self.conn.transaction(force_rollback=True):
            self.conn.execute('UPDATE public.dentro_iaia_municipal_page_proof SET proof_id=%s WHERE proof_id=%s',
                              (new_id, page['proof_id']))
            pilot = next(r for r in self._summary()['pilots'] if r['cohort'] == CITY)
            self.assertEqual(pilot['configured_exact_issue_pages'], denominator(2, 2))
            self.conn.execute('UPDATE public.dentro_iaia_municipal_page_proof SET source_digest=%s WHERE proof_id=%s',
                              (page['page_digest'], new_id))
            pilot = next(r for r in self._summary()['pilots'] if r['cohort'] == CITY)
            self.assertEqual(pilot['configured_exact_issue_pages'], denominator(2, 1))

    def test_latest_event_gap_is_visible_and_older_success_stays_withheld(self):
        with self.conn.transaction(force_rollback=True):
            policy_sha = digest(canonical(EVENT))
            result = {'state': 'unresolved', 'observations': {}, 'gaps': [{'source': 'diary', 'reason': 'C4.3 injected failure'}]}
            check_id = digest(canonical([policy_sha, result]))
            self.conn.execute('''INSERT INTO public.dentro_iaia_event_route_check
                (check_id,check_sequence,route_key,policy_digest,policy,result,state) OVERRIDING SYSTEM VALUE
                SELECT %s,max(check_sequence)+1,%s,%s,%s,%s,'unresolved' FROM public.dentro_iaia_event_route_check''',
                (check_id, EVENT['route_key'], policy_sha, Jsonb(EVENT), Jsonb(result)))
            latest = event_check(self.conn, EVENT, [TRIB])
            self.assertEqual((latest['check_id'], latest['state']), (check_id, 'unresolved'))
            self.assertEqual(latest['source_observations'], denominator(9, 0))
            self.assertNotIn('authority_edges', latest)
            fed = next(r for r in self._summary()['pilots'] if r['cohort'] == FED)
            self.assertEqual(fed['configured_event_checks'], denominator(2, 1))

    def test_event_policy_or_origin_revocation_withholds_route(self):
        current = next(r for r in self._items('event_check') if r['route_key'] == EVENT['route_key'])
        with self.conn.transaction(force_rollback=True):
            changed = deepcopy(EVENT)
            changed['reader_limits']['historical_status'] = 'Synthetic policy change'
            self.assertEqual(event_check(self.conn, changed, [TRIB])['state'], 'withheld')
            self.conn.execute('''DELETE FROM public.dentro_iaia_event_route_source WHERE check_id=%s AND source_key='diary' ''',
                              (current['check_id'],))
            latest = event_check(self.conn, EVENT, [TRIB])
            self.assertEqual(latest['state'], 'withheld')
            self.assertNotIn('origins', latest)


if __name__ == '__main__':
    unittest.main()
