import unittest
from datetime import datetime

from app.ingestion_lifecycle import currentness


class IngestionLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.clock = datetime.fromisoformat('2026-11-04T12:00:00-03:00')
        self.workspace = {'kind': 'edition', 'identity_state': 'confirmed', 'original_published_at': '2026-10-01',
                          'institution_id': 'verified-institution'}
        self.role = {'id': 'role-it', 'is_it': True, 'regime': 'statutory',
                     'workplaces': [{'state': 'AA', 'basis': 'explicit_workplace'}], 'block_id': 'block-it'}

    def event(self, kind, value=None, **changes):
        return {'type': kind, 'value': value, 'scope': 'all', 'subjects': [], 'published_at': '2026-10-01',
            'effective_at': None, 'evidence': [{'source_url': 'https://publisher.example.org/edital.pdf',
                'page': 2, 'passage': 'Official operative passage', 'text_sha256': 'a' * 64}], **changes}

    def schedule(self, **scope):
        return [self.event('registration_opening', '2026-11-01', **scope),
                self.event('registration_deadline', '2026-11-30', **scope)]

    def decide(self, events, roles=None, **workspace):
        return currentness({**self.workspace, **workspace}, [self.role] if roles is None else roles,
                           events, complete_roles=True, now=self.clock)

    def test_confirmed_it_regime_workplace_and_schedule_are_required_for_active(self):
        self.assertEqual(self.decide(self.schedule())['stage'], 'registration_open')
        unknown = self.decide(self.schedule(), identity_state='provisional')
        self.assertEqual(unknown['inclusion'], 'preliminary')
        self.assertIn('confirmed_edition_identity', unknown['unknown_fields'])
        for field, value in (('is_it', None), ('regime', None), ('workplaces', [])):
            result = self.decide(self.schedule(), roles=[{**self.role, field: value}])
            self.assertEqual(result['inclusion'], 'preliminary')

    def test_future_opening_is_published_and_missing_dates_are_not_open(self):
        result = self.decide([self.event('registration_opening', '2026-12-01')])
        self.assertEqual(result['stage'], 'published')
        self.assertEqual(result['inclusion'], 'active')
        for events in ([], [self.event('registration_opening', '2026-11-01')]):
            result = self.decide(events)
            self.assertEqual(result['inclusion'], 'preliminary')
            self.assertFalse(result['profile_analysis_allowed'])

    def test_role_homologation_does_not_finalize_another_open_it_role(self):
        other = {**self.role, 'id': 'role-other-it'}
        events = self.schedule() + [self.event('finalized', scope='roles', subjects=['role-it'])]
        result = self.decide(events, roles=[self.role, other])
        self.assertEqual(result['inclusion'], 'active')
        self.assertEqual(result['role_ids'], ['role-other-it'])

    def test_block_homologation_applies_only_to_its_block(self):
        other = {**self.role, 'id': 'other', 'block_id': 'another-block'}
        result = self.decide(self.schedule() + [self.event('finalized', scope='blocks', subjects=['block-it'])], roles=[self.role, other])
        self.assertEqual(result['role_ids'], ['other'])

    def test_whole_contest_terminal_event_excludes_even_without_roles_or_prior_opportunity(self):
        for kind in ('finalized', 'cancelled', 'suspended'):
            result = self.decide([self.event(kind)], roles=[])
            self.assertEqual(result['inclusion'], 'excluded')
            self.assertEqual(result['stage'], kind)

    def test_newer_explicit_reopening_supersedes_closure_but_old_dates_do_not(self):
        events = [self.event('registration_deadline', '2026-10-15'), self.event('suspended', published_at='2026-10-20'),
            self.event('reopening', published_at='2026-11-01'),
            self.event('registration_opening', '2026-11-02', published_at='2026-11-01'),
            self.event('registration_deadline', '2026-11-20', published_at='2026-11-01')]
        self.assertEqual(self.decide(events)['stage'], 'registration_open')
        self.assertEqual(self.decide(events[:3])['inclusion'], 'preliminary')

    def test_conflicting_events_do_not_invent_a_tiebreak(self):
        for events in (self.schedule() + [self.event('registration_deadline', '2026-10-15')],
                       self.schedule() + [self.event('suspended'), self.event('reopening')],
                       self.schedule() + [self.event('finalized', scope='unresolved')]):
            self.assertEqual(self.decide(events)['inclusion'], 'preliminary')

    def test_future_effective_suspension_does_not_apply_early(self):
        events = self.schedule() + [self.event('suspended', effective_at='2026-12-01')]
        self.assertEqual(self.decide(events)['inclusion'], 'active')

    def test_new_download_or_amendment_does_not_refresh_old_original_date(self):
        result = self.decide(self.schedule(), original_published_at='2010-01-01')
        self.assertEqual(result['reason'], 'original_publication_before_window')

    def test_future_publications_are_excluded_for_editions_and_authorizations(self):
        for kind in ('edition', 'authorization'):
            result = self.decide(self.schedule(), kind=kind, scope_verified=True, original_published_at='2026-11-05')
            self.assertEqual(result['reason'], 'original_publication_after_clock')
            self.assertEqual(result['inclusion'], 'excluded')
            self.assertFalse(result['profile_analysis_allowed'])
        today = self.decide(self.schedule(), original_published_at='2026-11-05T00:30:00+00:00')
        self.assertEqual(today['inclusion'], 'active')

    def test_original_publication_uses_the_brazilian_day_at_the_five_year_boundary(self):
        result = self.decide(self.schedule(), original_published_at='2021-11-04T00:30:00+00:00')
        self.assertEqual(result['reason'], 'original_publication_before_window')

    def test_authorization_shows_unknowns_until_fully_allocated(self):
        result = self.decide([], roles=[], kind='authorization', scope_verified=True)
        self.assertEqual(result['inclusion'], 'active')
        self.assertIn('it_roles', result['unknown_fields'])
        self.assertEqual(self.decide([], roles=[], kind='authorization', scope_verified=True, allocation_complete=True)['reason'],
                         'authorization_fully_allocated')

    def test_all_non_it_or_unsupported_roles_are_excluded_only_after_complete_role_processing(self):
        non_it = {**self.role, 'is_it': False}
        self.assertEqual(self.decide(self.schedule(), roles=[non_it])['reason'], 'no_it_roles')
        result = currentness(self.workspace, [non_it], self.schedule(), complete_roles=False, now=self.clock)
        self.assertEqual(result['inclusion'], 'preliminary')
        self.assertEqual(self.decide(self.schedule(), roles=[{**self.role, 'regime': 'temporary'}])['reason'], 'unsupported_employment_regime')

    def test_expired_registration_has_no_exam_completed_phase(self):
        result = self.decide([self.event('registration_opening', '2026-09-01'), self.event('registration_deadline', '2026-10-01')])
        self.assertEqual(result['stage'], 'registration_closed')
        self.assertEqual(result['inclusion'], 'excluded')

    def test_global_deadline_excludes_even_before_roles_are_fully_processed(self):
        for roles in ([], [self.role]):
            result = currentness(self.workspace, roles, [self.event('registration_deadline', '2026-10-01')],
                                 complete_roles=False, now=self.clock)
            self.assertEqual(result['inclusion'], 'excluded')
            self.assertEqual(result['stage'], 'registration_closed')

    def test_recent_scoped_reopening_or_unknown_eligibility_is_not_globally_discarded(self):
        closed = [self.event('registration_deadline', '2026-10-01')]
        scoped = self.schedule(scope='roles', subjects=['role-it'])
        scoped = [{**event, 'published_at': '2026-11-01'} for event in scoped]
        for extra in (scoped, [self.event('reopening', scope='roles', subjects=['role-it'], published_at='2026-11-01')]):
            result = currentness(self.workspace, [{**self.role, 'regime': None}], closed + extra,
                                 complete_roles=False, now=self.clock)
            self.assertEqual(result['inclusion'], 'preliminary')

    def test_old_or_not_yet_effective_scoped_schedules_do_not_prevent_global_closure(self):
        closed = self.event('registration_deadline', '2026-10-15', published_at='2026-10-10')
        for extra in (self.event('registration_opening', '2026-09-01', scope='roles', subjects=['role-it'], published_at='2026-09-01'),
                      self.event('registration_deadline', '2026-12-30', scope='roles', subjects=['role-it'], effective_at='2026-12-01')):
            result = currentness(self.workspace, [self.role], [closed, extra], complete_roles=False, now=self.clock)
            self.assertEqual(result['inclusion'], 'excluded')

    def test_scoped_reopening_restores_only_its_role(self):
        other = {**self.role, 'id': 'other-it'}
        closed = self.event('registration_deadline', '2026-10-15', published_at='2026-10-10')
        reopened = self.event('reopening', scope='roles', subjects=['role-it'], published_at='2026-11-01')
        schedule = [{**event, 'published_at': '2026-11-01'}
                    for event in self.schedule(scope='roles', subjects=['role-it'])]
        result = self.decide([closed, reopened, *schedule], roles=[self.role, other])
        self.assertEqual(result['inclusion'], 'active')
        self.assertEqual(result['role_ids'], ['role-it'])

    def test_malformed_events_cannot_become_confirmed_facts(self):
        for event in (self.event('finalized', evidence=[]), self.event('registration_deadline'),
                      self.event('registration_deadline', 'not-a-date'), self.event('registration_deadline', '2026-11-04T12:00:00')):
            with self.assertRaises(ValueError):
                self.decide([event])
