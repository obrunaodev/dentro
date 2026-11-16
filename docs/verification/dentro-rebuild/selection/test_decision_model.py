"""Finite synthetic A2.3 regression cases; no real official assertions."""
import unittest
from decision_model import Body, Offering, Selections, Window


class CutoffTests(unittest.TestCase):
    def test_exact_boundary_and_registration_vs_final(self):
        open_role = Offering(1, "current", Window(100, 100))
        self.assertTrue(open_role.admission(99))
        self.assertFalse(open_role.admission(100))
        self.assertEqual(open_role.preservation(100), "history")
        final = Offering(2, "final", Window(100, 100), Window(200, 200))
        self.assertEqual(final.preservation(99), "protected")
        self.assertFalse(final.admission(99))

    def test_date_only_overlap_does_not_admit_new(self):
        role = Offering(1, "current", Window(100, 199))
        for instant, expected in [(99, "protected"), (100, "pending"),
                                  (150, "pending"), (199, "history"), (200, "history")]:
            self.assertEqual(role.preservation(instant), expected)
        self.assertFalse(role.admission(150))

    def test_missing_scope_or_deadline_is_not_open(self):
        for role in [Offering(1, "unknown", Window(100, 100)),
                     Offering(1, "current", None)]:
            self.assertFalse(role.admission(1))
            self.assertEqual(role.preservation(1), "pending")

    def test_final_publication_uncertainty_and_backdated_effective_date(self):
        # Effective/signature dates cannot substitute for final-publication time.
        role = Offering(1, "final", Window(300, 300), Window(100, 199))
        self.assertEqual(role.preservation(90), "protected")
        self.assertEqual(role.preservation(150), "pending")
        self.assertEqual(role.preservation(200), "history")


    def test_preparatory_admission_and_independent_decisive_cutoff(self):
        authorized = Offering(1, "authorized", None)
        self.assertTrue(authorized.admission(10))
        self.assertEqual(authorized.preservation(10), "protected")
        final = Offering(1, "final", None, Window(10, 10))
        self.assertEqual(final.preservation(11), "history")
        unknown = Offering(1, "unknown", Window(10, 10))
        self.assertEqual(unknown.preservation(11), "history")

    def test_external_input_validation(self):
        for values in [(True, 2), (-1, 2), (3, 2)]:
            with self.assertRaises(ValueError):
                Window(*values)
        with self.assertRaises(ValueError):
            Offering(1, "final", Window(1, 1))


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.state = Selections()
        for contest in ("c1", "c2", "c3", "c4"):
            self.state.publish(contest, "A", Offering(1, "current", Window(100, 100)))
        self.state.publish("c1", "B", Offering(1, "current", Window(100, 100)))

    def test_four_serialized_contenders_get_three_slots(self):
        outcomes = [self.state.activate("ana", c, "A", 1)
                    for c in ("c1", "c2", "c3", "c4")]
        self.assertEqual(outcomes, ["activated"] * 3 + ["denied_slots"])
        self.assertEqual(self.state.activate("bruno", "c4", "A", 1), "activated")

    def test_multiple_roles_one_slot_and_late_focus_cannot_borrow_anchor(self):
        self.state.activate("ana", "c1", "A", 1)
        self.assertEqual(self.state.sequence["c1"], 2)
        self.assertEqual(self.state.activate("ana", "c1", "A", 1), "existing")
        self.assertEqual(self.state.sequence["c1"], 2)
        self.assertEqual(self.state.activate("ana", "c1", "B", 100), "denied_cutoff")
        self.assertEqual(self.state.activate("ana", "c1", "B", 2), "activated")
        self.assertEqual(self.state.sequence["c1"], 3)
        self.state.activate("ana", "c2", "A", 2)
        self.assertEqual(self.state.activate("ana", "c3", "A", 2), "activated")
        self.assertEqual(len(self.state.workspaces), 3)
        self.assertEqual(self.state.workspaces[("ana", "c1")].focuses["B"], (2, 1))

    def test_archive_frees_slot_preserves_citations_no_closed_reactivation(self):
        self.state.activate("ana", "c1", "A", 1)
        self.state.cite("ana", "c1", "e1")
        self.state.archive("ana", "c1")
        self.assertEqual(self.state.activate("ana", "c1", "A", 100), "denied_cutoff")
        self.assertEqual(self.state.workspaces[("ana", "c1")].citations, {"e1"})
        for contest in ("c2", "c3", "c4"):
            self.assertEqual(self.state.activate("ana", contest, "A", 2), "activated")

    def test_partial_final_does_not_close_other_role(self):
        self.state.publish("c1", "A", Offering(2, "final", Window(100, 100), Window(200, 200)))
        self.assertEqual(self.state.activate("ana", "c1", "A", 2), "denied_cutoff")
        self.assertEqual(self.state.activate("ana", "c1", "B", 2), "activated")

    def test_late_closure_corrects_entitlement_but_keeps_workspace(self):
        self.state.activate("ana", "c1", "A", 90)
        self.state.publish("c1", "A", Offering(2, "current", Window(50, 50)))
        role = self.state.offerings[("c1", "A")]
        self.assertEqual(role.preservation(90), "history")
        self.assertIn(("ana", "c1"), self.state.workspaces)
        self.assertEqual(self.state.activate("ana", "c1", "A", 120), "existing")
        self.assertEqual(self.state.activate("bruno", "c1", "A", 120), "denied_cutoff")

    def test_reopening_retraction_and_old_arrival(self):
        self.state.activate("ana", "c1", "A", 1)
        for revision, status in [(2, "cancelled"), (3, "final")]:
            final = Window(90, 90) if status == "final" else None
            self.state.publish("c1", "A", Offering(revision, status, Window(100, 100), final))
            self.assertEqual(self.state.activate("bruno", "c1", "A", 2), "denied_cutoff")
        corrected = Offering(4, "current", Window(300, 300))
        self.state.publish("c1", "A", corrected)
        self.assertEqual(self.state.activate("bruno", "c1", "A", 210), "activated")
        self.assertEqual(self.state.publish("c1", "A", Offering(2, "cancelled", Window(100, 100))), "stale")
        self.assertEqual(self.state.offerings[("c1", "A")], corrected)
        self.assertEqual(self.state.workspaces[("ana", "c1")].focuses["A"], (1, 1))


    def test_same_role_different_workplace_is_independent_offering(self):
        self.state.publish("c1", "TI-MG", Offering(1, "current", Window(10, 10)))
        self.state.publish("c1", "TI-DF", Offering(1, "current", Window(100, 100)))
        self.assertEqual(self.state.activate("ana", "c1", "TI-DF", 50), "activated")
        self.assertEqual(self.state.activate("ana", "c1", "TI-MG", 50), "denied_cutoff")

    def test_revision_conflict_gap_and_account_deletion(self):
        with self.assertRaises(ValueError):
            self.state.publish("c1", "A", Offering(1, "cancelled", Window(100, 100)))
        with self.assertRaises(ValueError):
            self.state.publish("c1", "A", Offering(3, "current", Window(100, 100)))
        self.state.activate("ana", "c1", "A", 1)
        self.state.activate("bruno", "c1", "A", 1)
        self.state.erase_owner("ana")
        self.assertEqual(self.state.activate("ana", "c1", "A", 1), "denied_owner")
        self.assertIn(("bruno", "c1"), self.state.workspaces)


class ReclaimTests(unittest.TestCase):
    def retired_body(self):
        body = Body(frozenset({"c1"}))
        body.scope("c1", 2, True, 3)
        body.fence("c1", 2, 3, frozenset())
        return body

    def test_fence_waits_for_actual_grants_not_delivery_receipt(self):
        body = Body(frozenset({"c1"}))
        body.scope("c1", 2, True, 3)
        manifest = frozenset({("ana", "workspace", "e1")})
        self.assertEqual(body.fence("c1", 2, 3, manifest), "hold")
        self.assertEqual(body.claim(True, False), "hold")
        with self.assertRaises(ValueError):
            body.fence("c1", 2, 3, frozenset())
        body.reference("ana", "workspace", "e1")
        self.assertEqual(body.fence("c1", 2, 3, manifest), "applied")
        self.assertEqual(body.claim(True, False), "hold")
        body.release("ana", "workspace", "e1")
        self.assertEqual(body.claim(True, False), 1)

    def test_partition_gap_or_unfenced_scope_holds(self):
        body = Body(frozenset({"c1", "c2"}))
        body.scope("c1", 2, True, 3)
        body.fence("c1", 2, 3, frozenset())
        self.assertEqual(body.claim(False, False), "hold")
        self.assertEqual(body.claim(True, True), "hold")
        body.scope("c2", 1, False, 1)
        self.assertEqual(body.claim(True, False), "hold")
        body.scope("c2", 2, True, 1)
        self.assertEqual(body.claim(True, False), "hold")
        body.fence("c2", 2, 1, frozenset())
        self.assertEqual(body.claim(True, False), 1)

    def test_shared_body_other_users_and_archived_citations(self):
        body = self.retired_body()
        body.reference("ana", "ref-archived-citation", "archived-citation")
        body.reference("bruno", "ref-other-act", "other-act")
        body.release("ana", "ref-archived-citation", "archived-citation")
        self.assertEqual(body.claim(True, False), "hold")
        body.release("bruno", "ref-other-act", "other-act")
        self.assertEqual(body.claim(True, False), 1)

    def test_correction_invalidates_old_fence_and_keeps_newly_active_scope(self):
        body = self.retired_body()
        body.scope("c1", 3, False, 3)
        self.assertEqual(body.claim(True, False), "hold")
        self.assertEqual(body.fence("c1", 2, 3, frozenset()), "hold")
        body.scope("c1", 4, True, 4)
        self.assertEqual(body.claim(True, False), "hold")
        body.fence("c1", 4, 4, frozenset())
        self.assertEqual(body.claim(True, False), 1)


    def test_workspace_release_cannot_remove_same_owner_citation(self):
        body = self.retired_body()
        body.reference("ana", "workspace", "same-file")
        body.reference("ana", "message-citation", "same-file")
        body.release("ana", "workspace", "same-file")
        self.assertEqual(body.claim(True, False), "hold")
        body.release("ana", "message-citation", "same-file")
        self.assertEqual(body.claim(True, False), 1)

    def test_correction_after_claim_requires_refetch_not_stale_generation_use(self):
        old = self.retired_body()
        old.claim(True, False)
        self.assertEqual(old.scope("c1", 3, False, 3), "refetch")
        self.assertEqual(old.reference("ana", "correction", "e1"), "refetch")
        fresh = old.refetched()
        self.assertEqual(fresh.reference("ana", "correction", "e1"), 2)
        old.finish(1)
        self.assertEqual(fresh.scopes["c1"], (3, False, 3))
        self.assertEqual(fresh.state, "available")


    def test_owner_erasure_cannot_resurrect_and_preserves_other_owner(self):
        body = self.retired_body()
        body.reference("ana", "workspace", "e1")
        body.reference("bruno", "workspace", "e1")
        body.erase_owner("ana")
        self.assertEqual(body.reference("ana", "late", "e1"), "denied_owner")
        self.assertEqual(body.claim(True, False), "hold")
        self.assertEqual(body.references, {("bruno", "workspace", "e1")})

    def test_missing_sibling_association_prevents_reclamation(self):
        body = Body(frozenset({"c1-A-MG", "c1-A-DF"}))
        body.scope("c1-A-MG", 2, True, 1)
        body.fence("c1-A-MG", 2, 1, frozenset())
        self.assertEqual(body.claim(True, False), "hold")
        body.scope("c1-A-DF", 2, False, 1)
        self.assertEqual(body.claim(True, False), "hold")


    def test_new_selection_watermark_requires_new_proof_without_source_change(self):
        body = self.retired_body()
        body.scope("c1", 2, True, 4)
        self.assertEqual(body.claim(True, False), "hold")
        body.fence("c1", 2, 4, frozenset())
        self.assertEqual(body.scope("c1", 2, True, 3), "stale")
        self.assertEqual(body.claim(True, False), 1)


    def test_newer_reopening_with_older_selection_snapshot_invalidates_proof(self):
        body = Body(frozenset({"c1"}))
        body.scope("c1", 1, True, 5)
        body.fence("c1", 1, 5, frozenset())
        self.assertEqual(body.scope("c1", 2, False, 4), "applied")
        self.assertEqual(body.scopes["c1"], (2, False, 5))
        self.assertEqual(body.claim(True, False), "hold")

    def test_history_reference_wins_before_delete_claim(self):
        body = self.retired_body()
        self.assertEqual(body.reference("ana", "ref-historical-file", "historical-file"), 1)
        self.assertEqual(body.claim(True, False), "hold")

    def test_claim_wins_refetch_new_generation_and_retry_old_delete(self):
        old = self.retired_body()
        self.assertEqual(old.claim(True, False), 1)
        self.assertEqual(old.reference("ana", "ref-historical-file", "historical-file"), "refetch")
        fresh = old.refetched()
        self.assertEqual(fresh.reference("ana", "ref-historical-file", "historical-file"), 2)
        self.assertEqual(old.finish(1), "deleted")
        self.assertEqual(old.finish(1), "deleted")
        self.assertEqual(fresh.state, "available")
        self.assertEqual(fresh.claim(True, False), "hold")
        with self.assertRaises(ValueError):
            fresh.finish(1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
