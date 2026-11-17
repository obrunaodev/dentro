"""Check lifecycle conclusions from exact scoped acts and incomplete dates."""
from datetime import date, datetime, timedelta, timezone
from unittest import TestCase
from uuid import uuid4

from .lifecycle import OfferingEvent, Registration, TimeEvidence, decide_lifecycle


def instant(day, hour=0):
    return datetime(2026, 11, day, hour, tzinfo=timezone.utc)


def evidence(day, hour=0):
    at = instant(day, hour)
    return TimeEvidence(at, at, 'UTC', at.isoformat())


def registration(opens=10, closes=14):
    return Registration(evidence(opens), evidence(closes))


class LifecycleTests(TestCase):
    def setUp(self):
        self.offering, self.sibling = uuid4(), uuid4()

    def create(self, kind, day, *, applies=None, window=None, published=None, observed=None):
        return OfferingEvent(applies or self.offering, uuid4(), 'a' * 64, kind,
                             published or evidence(day), window, observed)

    def decision(self, events, day, hour=0):
        return decide_lifecycle(self.offering, events, instant(day, hour))

    def test_authorization_edital_open_and_closed_use_separate_clocks(self):
        authorized = self.create('authorized', 5)
        opening = self.create('opening', 7, window=registration())
        for day, status, eligible in (
            (6, 'authorized', True), (7, 'edital_published', True),
            (10, 'registration_open', True), (13, 'registration_open', True),
            (14, 'registration_closed', False),
        ):
            with self.subTest(day=day):
                decision = self.decision((opening, authorized), day)
                self.assertEqual((decision.status, decision.eligible), (status, eligible))

    def test_registration_homologation_and_sibling_final_cannot_close_this_offering(self):
        opening = self.create('opening', 7, window=registration())
        registration_approval = self.create('registration_confirmation', 15)
        partial_final = self.create('final', 16, applies=self.sibling)
        events = opening, partial_final, registration_approval
        self.assertEqual(self.decision(events, 17).status, 'registration_closed')
        this_final = self.create('final', 18)
        decision = self.decision((this_final,) + events, 18)
        self.assertEqual((decision.status, decision.eligible), ('finalized', False))
        self.assertEqual(decision.final_publication, this_final.published)
        self.assertEqual(decision.stage_evidence, (this_final,))
        self.assertEqual(decision.registration_evidence, (opening,))

    def test_replayed_old_opening_or_correction_cannot_reopen_a_final_offering(self):
        original = self.create('opening', 7, window=registration())
        moved = self.create('deadline_change', 15, window=registration(18, 24))
        final = self.create('final', 16)
        later_edit = self.create('opening', 17, window=registration(18, 24))
        events = final, moved, original, later_edit, original
        self.assertEqual(self.decision(events, 19).status, 'finalized')
        reopened = self.create('reopened', 18, window=registration(19, 22))
        self.assertEqual(self.decision((reopened,) + events, 19).status, 'registration_open')

    def test_suspend_cancel_and_explicit_reopen_have_independent_evidence(self):
        original = self.create('opening', 7, window=registration())
        suspended = self.create('suspended', 11)
        cancelled = self.create('cancelled', 13)
        unknown_reopening = self.create('reopened', 15)
        reopened = self.create('reopened', 17, window=registration(18, 21))
        events = reopened, suspended, original, cancelled, unknown_reopening
        for day, status in ((11, 'suspended'), (13, 'cancelled'),
                            (15, 'verification_pending'), (18, 'registration_open')):
            with self.subTest(day=day):
                self.assertEqual(self.decision(events, day).status, status)

    def test_unusable_amendment_withdraws_old_deadline_then_converges(self):
        original = self.create('opening', 7, window=registration())
        gap = self.create('deadline_gap', 9)
        decision = self.decision((gap, original), 11)
        self.assertEqual((decision.status, decision.eligible, decision.registration),
                         ('verification_pending', False, None))
        self.assertEqual(decision.registration_evidence, (gap,))
        amended = self.create('deadline_change', 12, window=registration(13, 16))
        decision = self.decision((amended, original, gap), 13)
        self.assertEqual((decision.status, decision.registration), ('registration_open', amended.registration))

    def test_older_unknown_scope_never_silently_retires_other_roles(self):
        original = self.create('opening', 7, window=registration())
        possible = self.create('stage_gap', 12)
        sibling = self.create('stage_gap', 14, applies=self.sibling)
        self.assertEqual(self.decision((original, sibling), 12).status, 'registration_open')
        decision = self.decision((original, sibling, possible), 12)
        self.assertEqual((decision.status, decision.eligible), ('verification_pending', False))
        self.assertIsNone(decision.final_publication)

    def test_ambiguous_same_day_final_and_reopening_remain_pending(self):
        official = TimeEvidence.local_day(date(2026, 11, 16), 'America/Sao_Paulo', '16/11/2026')
        final = self.create('final', 16, published=official)
        reopened = self.create('reopened', 16, window=registration(17, 23), published=evidence(16, 16))
        first = self.decision((final, reopened), 17)
        self.assertEqual(first, self.decision((reopened, final), 17))
        self.assertEqual((first.status, first.eligible, first.final_publication),
                         ('verification_pending', False, None))
        self.assertCountEqual(first.stage_evidence, (final, reopened))

    def test_uncertain_publication_holds_final_and_reopen_until_confirmed(self):
        official = TimeEvidence.local_day(date(2026, 11, 16), 'America/Sao_Paulo', '16/11/2026')
        opening = self.create('opening', 6, window=registration(8, 20))
        final = self.create('final', 16, published=official)
        uncertain = self.decision((opening, final), 16, 5)
        self.assertEqual((uncertain.status, uncertain.eligible, uncertain.retired),
                         ('verification_pending', False, False))
        self.assertEqual(uncertain.registration, opening.registration)
        verified = self.create('final', 16, published=official, observed=instant(16, 5))
        self.assertEqual(self.decision((opening, verified), 16, 5).status, 'finalized')
        reopening_day = TimeEvidence.local_day(date(2026, 11, 17), 'America/Sao_Paulo', '17/11/2026')
        reopened = self.create('reopened', 17, published=reopening_day, window=registration(17, 23))
        pending = self.decision((verified, reopened), 17, 5)
        self.assertEqual((pending.status, pending.eligible, pending.retired),
                         ('verification_pending', False, True))
        self.assertEqual(pending.final_publication.earliest, official.earliest)
        self.assertEqual(pending.final_publication.latest, verified.first_observed_at)
        self.assertEqual(self.decision((reopened, opening, verified), 18, 5).status, 'registration_open')

    def test_uncertain_deadline_amendment_blocks_selection_and_withdraws_old_date(self):
        original = self.create('opening', 7, window=registration(8, 20))
        official = TimeEvidence.local_day(date(2026, 11, 14), 'America/Sao_Paulo', '14/11/2026')
        gap = self.create('deadline_gap', 14, published=official)
        pending = self.decision((original, gap), 14, 5)
        self.assertEqual((pending.status, pending.eligible, pending.registration),
                         ('verification_pending', False, None))
        self.assertIn(gap, pending.registration_evidence)

    def test_late_suspension_cannot_restore_a_retired_offering(self):
        suspended = self.create('suspended', 18)
        for action, expected in (('final', 'finalized'), ('cancelled', 'cancelled')):
            with self.subTest(action=action):
                concluded = self.create(action, 14)
                decision = self.decision((suspended, concluded), 19)
                self.assertEqual((decision.status, decision.eligible, decision.retired),
                                 (expected, False, True))
        possible_retraction = self.create('stage_gap', 19)
        decision = self.decision((possible_retraction, self.create('final', 14)), 20)
        self.assertEqual((decision.status, decision.eligible, decision.retired),
                         ('verification_pending', False, True))

    def test_duplicate_final_does_not_move_cutoff_and_new_epoch_has_own_final(self):
        first_final = self.create('final', 12)
        confirmatory_final = self.create('final', 14)
        decision = self.decision((first_final, confirmatory_final), 15)
        self.assertEqual(decision.final_publication, first_final.published)
        self.assertEqual(decision.final_publication.relation(instant(13)), 'after')
        self.assertCountEqual(decision.stage_evidence, (first_final, confirmatory_final))
        reopened = self.create('reopened', 17, window=registration(18, 21))
        second_final = self.create('final', 25)
        decision = self.decision((second_final, first_final, reopened, confirmatory_final), 26)
        self.assertEqual(decision.final_publication, second_final.published)

    def test_equivalent_origin_proofs_coalesce_and_remain_citable(self):
        original = self.create('opening', 7, window=registration())
        mirror = OfferingEvent(self.offering, original.act_id, 'b' * 64, original.kind,
                               original.published, original.registration)
        decision = self.decision((mirror, original, mirror), 11)
        self.assertEqual(decision, self.decision((original, mirror), 11))
        self.assertEqual(decision.status, 'registration_open')
        self.assertCountEqual(decision.stage_evidence, (original, mirror))

    def test_receipt_orders_same_day_final_before_exact_reopening(self):
        official = TimeEvidence.local_day(date(2026, 11, 16), 'America/Sao_Paulo', '16/11/2026')
        final = self.create('final', 16, published=official, observed=instant(16, 11))
        alias = OfferingEvent(self.offering, final.act_id, 'b' * 64, 'final', official,
                              first_observed_at=instant(17))
        reopened = self.create('reopened', 16, published=evidence(16, 17), window=registration(17, 20))
        until_reopen = self.decision((final, alias, reopened), 16, 16)
        self.assertEqual(until_reopen.final_publication.latest, instant(16, 11))
        self.assertEqual(until_reopen.stage_evidence[0].published, official)
        decision = self.decision((alias, reopened, final), 18)
        self.assertEqual((decision.status, decision.eligible, decision.retired),
                         ('registration_open', True, False))

    def test_date_only_cutoff_does_not_invent_a_midnight(self):
        deadline = TimeEvidence.local_day(date(2026, 11, 14), 'America/Sao_Paulo', '14/11/2026')
        opening = self.create('opening', 7, window=Registration(evidence(8), deadline))
        self.assertEqual(deadline.earliest, instant(14, 3))
        self.assertEqual(deadline.latest, instant(15, 3) - timedelta(microseconds=1))
        self.assertEqual(self.decision((opening,), 14, 2).status, 'registration_open')
        self.assertEqual(self.decision((opening,), 14, 3).status, 'verification_pending')
        self.assertEqual(self.decision((opening,), 15, 3).status, 'registration_closed')
        self.assertEqual(deadline.relation(deadline.latest), 'after')

    def test_daylight_saving_midnight_and_inclusive_deadline_precision(self):
        historic = TimeEvidence.local_day(date(2018, 11, 4), 'America/Sao_Paulo', '04/11/2018')
        self.assertEqual(historic.earliest.hour, 3)
        self.assertEqual(historic.latest - historic.earliest, timedelta(hours=23, microseconds=-1))
        first_forbidden = instant(15)
        deadline = TimeEvidence(first_forbidden, first_forbidden, 'UTC', 'dia 14 até 23:59:59 inclusive')
        self.assertEqual(deadline.relation(first_forbidden - timedelta(seconds=1)), 'before')
        self.assertEqual(deadline.relation(first_forbidden), 'after')

    def test_registration_confirmation_alone_and_unknown_edital_deadline_deny_eligibility(self):
        confirmation = self.create('registration_confirmation', 8)
        self.assertEqual(self.decision((confirmation,), 10).status, 'verification_pending')
        decision = self.decision((self.create('opening', 7), confirmation), 10)
        self.assertEqual((decision.status, decision.eligible), ('edital_published', False))

    def test_invalid_fields_and_conflicting_same_act_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'explicit gap'):
            self.create('deadline_change', 7)
        with self.assertRaisesRegex(ValueError, 'does not belong'):
            self.create('final', 7, window=registration())
        first = self.create('final', 7)
        contradiction = OfferingEvent(first.offering_id, first.act_id, first.scope_proof_id, 'reopened', first.published)
        with self.assertRaisesRegex(ValueError, 'Conflicting inputs'):
            self.decision((first, contradiction), 10)
        with self.assertRaisesRegex(ValueError, 'aware datetime'):
            decide_lifecycle(self.offering, (first,), datetime(2026, 11, 10))
