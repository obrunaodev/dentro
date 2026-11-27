import unittest

from tools.score_opening_coverage import score


IDENTITY = dict(scope='municipal:legislative:42:example', issuer='Câmara A', edital='1/2026',
                original_url='https://example.test/edicao.pdf', published_on='2026-11-01')
DEADLINE = '2026-11-20T16:00:00-03:00'
AS_OF = '2026-11-25T12:00:00-03:00'
TIMELY = '2026-11-02T01:30:00Z'  # Nov 1 at the publisher.
CONTROL = dict(**IDENTITY, id='A', deadline=DEADLINE, timezone='America/Sao_Paulo',
               publisher='https://example.test/diario', verification='opening pages 2 and 9')
HISTORY = dict(scope=IDENTITY['scope'], **{'from': '2026-11-01T00:00:00-03:00',
                                           'through': DEADLINE}, evidence='complete versioned public history')
PUBLIC = dict(**IDENTITY, contest_id='c1', lane='confirmed', observed_at=TIMELY,
              evidence='captured browser row and time', signed_receipt='iaia-events/sequence/digest')
DELIVERY = dict(**IDENTITY, stage='signed_delivery', status='passed', observed_at=TIMELY,
                evidence='receiver acknowledgement', contest_id='c1', signed_receipt=PUBLIC['signed_receipt'],
                mode='unattended', lineage_evidence='scheduled root/date run and job-to-ack chain')


def evaluate(*public, controls=(CONTROL,), stages=(), checks=(), history=(), as_of=AS_OF):
    return score({'method': 'independently checked retained official documents', 'openings': list(controls)},
                 {'blind_run': 'frozen neutral acquisition', 'stages': list(stages), 'public': list(public),
                  'history': list(history), 'route_checks': list(checks)}, as_of)


class OpeningCoverageTest(unittest.TestCase):
    def test_lanes_promote_once_and_autonomy_requires_timed_exact_lineage(self):
        pending = dict(PUBLIC, lane='to_confirm')
        confirmed = dict(PUBLIC, observed_at='2026-11-04T12:00:00Z')
        for changes, modes in [({}, ['unattended']), ({'mode': 'manual'}, ['manual']),
                               ({'mode': 'replay'}, ['replay']), ({'signed_receipt': 'unrelated'}, []),
                               ({'contest_id': 'other'}, []), ({'observed_at': AS_OF}, [])]:
            with self.subTest(changes=changes):
                result = evaluate(pending, confirmed, confirmed, stages=[dict(DELIVERY, **changes)])
                case, = result['cases']
                self.assertEqual(case['outcome'], 'confirmed_before_deadline')
                self.assertEqual(case['timely_confirmed_modes'], modes)
                self.assertEqual(case['confirmed_unattended_before_deadline'], modes == ['unattended'])
                self.assertEqual(case['seen_on_publication_day'], ['to_confirm'])
                self.assertEqual(result['matured_deadlines']['denominator'], 1)
        case, = evaluate(pending, stages=[DELIVERY])['cases']
        self.assertEqual(case['outcome'], 'to_confirm_before_deadline')
        self.assertFalse(case['confirmed_unattended_before_deadline'])

    def test_verified_alias_can_change_exact_spelling_and_original_url(self):
        alias = dict(edital='01/2026', issuer='Câmara Municipal A', original_url='https://example.test/act',
                     verification='same signed opening on official act-specific permalink')
        other = dict(PUBLIC, **{k: v for k, v in alias.items() if k != 'verification'})
        controls = [dict(CONTROL, aliases=[alias])]
        result = evaluate(other, controls=controls)
        self.assertTrue(result['cases'][0]['confirmed_before_deadline'])
        for field, value in [('scope', 'another scope'), ('published_on', '2026-11-02'),
                             ('edital', '2/2026'), ('issuer', 'Câmara B'), ('original_url', 'https://x.test/1')]:
            with self.subTest(field=field):
                result = evaluate(dict(other, **{field: value}), controls=controls)
                self.assertEqual(result['unmatched_observations'], {'public': 1})
                self.assertEqual(result['cases'][0]['outcome'], 'timing_unknown')

    def test_hits_cannot_supply_their_own_reference_or_denominate_repeated_openings(self):
        self.assertEqual(evaluate(PUBLIC, controls=[])['verified_openings'], 0)
        for other in [CONTROL, dict(CONTROL, id='B', original_url='https://x.test/same-opening')]:
            with self.assertRaisesRegex(ValueError, 'Repeated reference opening'):
                evaluate(controls=[CONTROL, other])
        with self.assertRaisesRegex(ValueError, 'nonempty verification'):
            evaluate(controls=[dict(CONTROL, verification='')])
        with self.assertRaisesRegex(ValueError, 'nonempty lineage_evidence'):
            evaluate(stages=[dict(DELIVERY, lineage_evidence='')])
        with self.assertRaisesRegex(ValueError, 'Conflicting provenance'):
            evaluate(PUBLIC, stages=[DELIVERY, dict(DELIVERY, mode='manual')])

    def test_unbounded_receipt_and_late_snapshot_cannot_backdate_public_visibility(self):
        for stamp in (None, DEADLINE, AS_OF):
            with self.subTest(stamp=stamp):
                case, = evaluate(dict(PUBLIC, observed_at=stamp), stages=[DELIVERY])['cases']
                self.assertEqual(case['outcome'], 'timing_unknown')
                self.assertEqual(case['untimed_public_rows'], int(stamp is None))
        late = dict(PUBLIC, observed_at=DEADLINE)
        self.assertEqual(evaluate(late, history=[HISTORY])['cases'][0]['outcome'], 'late')
        self.assertEqual(evaluate(history=[HISTORY])['cases'][0]['outcome'], 'missed')
        partial = dict(HISTORY, **{'from': '2026-11-02T00:00:00-03:00'})
        self.assertEqual(evaluate(late, history=[partial])['cases'][0]['outcome'], 'timing_unknown')

    def test_day_only_cutoff_preserves_uncertainty_and_requires_zone(self):
        control = dict(CONTROL, deadline='2026-11-20')
        history = [dict(HISTORY, through=AS_OF)]
        for stamp, outcome in [('2026-11-20T02:59:59Z', 'confirmed_before_deadline'),
                               ('2026-11-20T03:00:00Z', 'timing_unknown'),
                               ('2026-11-21T03:00:00Z', 'late')]:
            with self.subTest(stamp=stamp):
                result = evaluate(dict(PUBLIC, observed_at=stamp), controls=[control], history=history)
                self.assertEqual(result['cases'][0]['outcome'], outcome)
        del control['timezone']
        with self.assertRaisesRegex(ValueError, 'timezone'):
            evaluate(controls=[control])
        with self.assertRaisesRegex(ValueError, 'precedes publication'):
            evaluate(controls=[dict(CONTROL, deadline='2026-10-31')])

    def test_as_of_censors_missing_deadline_future_appearances_and_future_openings(self):
        result = evaluate(dict(PUBLIC, observed_at=AS_OF), as_of=TIMELY)
        self.assertEqual(result['cases'][0]['outcome'], 'deadline_pending')
        self.assertEqual(result['matured_deadlines']['denominator'], 0)
        self.assertEqual(result['cases'][0]['first_observed_by_lane'], {})
        result = evaluate(PUBLIC, as_of=TIMELY, controls=[dict(CONTROL, deadline=None)])
        self.assertEqual(result['cases'][0]['outcome'], 'deadline_unknown')
        self.assertFalse(result['cases'][0]['confirmed_before_deadline'])
        result = evaluate(as_of='2026-11-01T01:00:00Z')
        self.assertEqual((result['verified_openings'], result['not_yet_published']), (0, ['A']))
        with self.assertRaisesRegex(ValueError, 'UTC offset'):
            evaluate(dict(PUBLIC, observed_at='2026-11-20T12:00:00'))

    def test_first_evidenced_failure_allows_only_matching_publisher_and_date(self):
        check = dict(scope=CONTROL['scope'], stage='date', status='failed', observed_at=TIMELY,
                     publisher=CONTROL['publisher'], evidence='dated route failure',
                     **{'from': '2026-10-31', 'through': '2026-11-01'})
        for changes in [{'scope': 'unknown'}, {'publisher': 'https://x.test'},
                        {'from': '2026-10-01', 'through': '2026-10-31'}, {'observed_at': '2027-01-01T00:00:00Z'}]:
            with self.subTest(changes=changes):
                case, = evaluate(checks=[dict(check, **changes)])['cases']
                self.assertIsNone(case['first_evidenced_failure_as_of'])
        partial = dict(IDENTITY, stage='linkage', status='failed', observed_at=AS_OF, evidence='held identity')
        case, = evaluate(checks=[check], stages=[partial])['cases']
        self.assertEqual(case['first_evidenced_failure_as_of']['stage'], 'date')
        case, = evaluate(checks=[check], stages=[partial, dict(partial, stage='qualification', status='passed')])['cases']
        self.assertEqual(case['first_evidenced_failure_as_of']['stage'], 'linkage')
        case, = evaluate(PUBLIC, checks=[check])['cases']
        self.assertIsNone(case['first_evidenced_failure_as_of'])
        with self.assertRaisesRegex(ValueError, 'completeness_evidence'):
            evaluate(checks=[dict(check, publisher='all_configured_roots')])
        case, = evaluate(checks=[dict(check, publisher='all_configured_roots', completeness_evidence='inventory')])['cases']
        self.assertEqual(case['first_evidenced_failure_as_of']['stage'], 'date')

    def test_duplicate_signed_ids_only_on_contemporaneous_capture_and_conflicting_parent_excluded(self):
        rows = [PUBLIC, dict(PUBLIC, contest_id='c2')]
        case, = evaluate(*rows)['cases']
        self.assertEqual(case['duplicate_public_ids'], ['c1', 'c2'])
        case, = evaluate(PUBLIC, dict(rows[1], observed_at=AS_OF))['cases']
        self.assertEqual(case['duplicate_public_ids'], [])
        controls = [CONTROL, dict(CONTROL, id='B', edital='2/2026')]
        result = evaluate(PUBLIC, dict(PUBLIC, edital='2/2026'), controls=controls, history=[HISTORY])
        self.assertEqual(result['outcomes']['timing_unknown'], 2)
        self.assertTrue(all(c['conflicting_public_ids'] == ['c1'] for c in result['cases']))

    def test_confirmation_and_unattended_receipt_cannot_predate_the_official_opening(self):
        old = '2025-10-01T12:00:00Z'
        control = dict(CONTROL)
        del control['timezone']
        for c in (control, CONTROL):
            with self.assertRaisesRegex(ValueError, 'prior publication'):
                evaluate(dict(PUBLIC, observed_at=old), controls=[c])
            case, = evaluate(PUBLIC, stages=[dict(DELIVERY, observed_at=old)], controls=[c])['cases']
            self.assertTrue(case['confirmed_before_deadline'])
            self.assertFalse(case['confirmed_unattended_before_deadline'])

    def test_unmatched_second_opening_on_same_catalog_id_is_an_identity_conflict(self):
        case, = evaluate(PUBLIC, dict(PUBLIC, edital='2/2026'), history=[HISTORY])['cases']
        self.assertEqual((case['outcome'], case['conflicting_public_ids']), ('timing_unknown', ['c1']))

    def test_unlocated_public_appearance_conflicts_with_proven_absence(self):
        case, = evaluate(dict(PUBLIC, observed_at=None), history=[HISTORY])['cases']
        self.assertEqual((case['outcome'], case['untimed_public_rows']), ('timing_unknown', 1))

    def test_manual_rescue_keeps_the_blind_failure_and_retry_chronology(self):
        fail = dict(IDENTITY, stage='route', status='failed', observed_at=TIMELY, evidence='neutral run failed')
        pass_ = dict(fail, status='passed', observed_at='2026-11-01T15:00:00Z')
        seen = dict(PUBLIC, observed_at='2026-11-04T12:00:00Z')
        case, = evaluate(seen, stages=[pass_, fail, dict(DELIVERY, mode='manual')])['cases']
        self.assertEqual(case['stage_diagnosis'], 'publicly_confirmed')
        self.assertEqual(case['first_blind_failure_as_of']['stage'], 'route')
        case, = evaluate(seen, stages=[pass_, fail, DELIVERY])['cases']
        self.assertIsNone(case['first_blind_failure_as_of'])
        later = dict(fail, stage='public_visibility', observed_at=AS_OF)
        case, = evaluate(seen, stages=[DELIVERY, later])['cases']
        self.assertTrue(case['confirmed_unattended_before_deadline'])
        self.assertEqual(case['first_evidenced_failure_as_of']['stage'], 'public_visibility')
