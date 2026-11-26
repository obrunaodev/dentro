"""Verify the public map cannot credit another issuer or revive an obsolete receipt."""

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import TestCase

from rebuild.listings.national_registry_batch import scopes
from tools.export_public_coverage import public_snapshot


EXEC = "municipal:executive:31:3106200"
LEG = "municipal:legislative:31:3106200"
PLACES = {EXEC: ("Belo Horizonte", "MG"), LEG: ("Belo Horizonte", "MG")}
NOW = datetime(2026, 11, 25, 19, tzinfo=timezone.utc)
DAY = date(2026, 11, 25)
URL = "https://official.example/diario"
RECEIPT = {"checkpoint_file": "private-checkpoint", "run_id": "private-id",
           "states": {"checked": 1}, "task_count": 1, "failed_retries": 0, "retries_pending": 0}


class PublicCoverageTests(TestCase):
    def test_published_map_contains_only_applicable_scopes_and_public_fields(self):
        path = Path(__file__).resolve().parents[1] / "rebuild/catalog/web/public/cobertura.json"
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(set(snapshot), {"as_of", "rows"})
        self.assertIsNotNone(datetime.fromisoformat(snapshot["as_of"]).utcoffset())
        self.assertEqual([r[0] for r in snapshot["rows"]], scopes())
        for scope, name, uf, status in snapshot["rows"]:
            self.assertTrue(name)
            self.assertEqual(len(uf), 0 if scope.startswith("federal:") else 2)
            self.assertIn(status, {"missing", "registered", "enrolled", "checked"})

    def test_shared_edition_does_not_mark_every_registered_power_checked(self):
        routes = [(EXEC, URL, "private-id"), (LEG, URL, "private-id")]
        shared = ("shared", URL, DAY, "complete", True, RECEIPT)
        scope = (EXEC, URL, DAY, "complete", True, RECEIPT)
        snapshot = public_snapshot(NOW, PLACES, routes, [scope, shared])
        self.assertEqual(snapshot, {"as_of": "2026-11-25T16:00:00-03:00", "rows": [
            [EXEC, "Belo Horizonte", "MG", "checked"], [LEG, "Belo Horizonte", "MG", "enrolled"]]})

    def test_unscoped_observation_must_match_sole_issuer_and_run(self):
        routes = [(LEG, URL, "old")]
        schedule = ("archive", URL, DAY, "complete", True, RECEIPT)
        held = public_snapshot(NOW, PLACES, routes, [schedule])
        self.assertEqual([r[-1] for r in held["rows"]], ["missing", "enrolled"])
        routes.append((LEG, URL, "private-id"))
        verified = public_snapshot(NOW, PLACES, routes, [schedule])
        self.assertEqual(verified["rows"][1][-1], "checked")

    def test_other_scope_or_replaced_url_cannot_qualify_even_when_receipt_is_clean(self):
        routes = [(LEG, URL, None)]
        schedules = [(EXEC, URL, DAY, "complete", True, RECEIPT),
                     (LEG, URL + "/old", DAY, "complete", True, RECEIPT)]
        result = public_snapshot(NOW, PLACES, routes, schedules)
        self.assertEqual([r[-1] for r in result["rows"]], ["missing", "registered"])

    def test_overdue_changed_partial_and_pending_are_only_enrolled(self):
        for day, state, same, receipt in [
            (DAY - timedelta(days=2), "complete", True, RECEIPT),
            (DAY, "complete", False, RECEIPT), (DAY, "pending", True, None),
            (DAY, "complete", True, dict(RECEIPT, states={"partial": 1})),
            (DAY, "complete", True, dict(RECEIPT, states={"empty": 1})),
            (DAY, "complete", True, dict(RECEIPT, states={"checked": 1, "empty": 1}, task_count=2)),
            (DAY, "complete", True, dict(RECEIPT, states={"empty": 1}, task_count=2)),
            (DAY, "complete", True, dict(RECEIPT, retries_pending=1))]:
            with self.subTest(day=day, state=state, same=same, receipt=receipt):
                observed = [(LEG, URL, day, state, same, receipt)]
                result = public_snapshot(NOW, PLACES, [(LEG, URL, None)], observed)
                self.assertEqual(result["rows"][1][-1], "enrolled")
