"""Synthetic regressions for the blind-run evaluator, never inputs to acquisition."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from blind_week import (acquisition_hashes, check_coverage, compare_candidates, daily_matrix,
                        expected_receipts, publication_days, request_cost, review_presence, root_chains)

ACT = {"id": "a", "geography": "federal", "identifiers": [
    {"url": "https://example.test/issue", "locator_required": True, "locator": "Section 3, p. 2, act 19"},
    {"url": "https://example.test/acts/19", "locator_required": False, "locator": ""}]}
DATES = {"a": ("2026-11-10", ["2026-11-10", "2026-11-11"])}


def candidate(url, **change):
    return {"lane": "federal", "source_id": "dir", "publication_id": "19",
            "publication_date": "2026-11-10", "official_url": url, "evidence_sha256": "1" * 64,
            "title": "Act 19", **change}


class BlindWeekTest(unittest.TestCase):
    def test_shared_edition_does_not_identify_an_act(self):
        item = candidate("https://example.test/issue")
        _, ledger = compare_candidates([ACT], DATES, [item], {})
        self.assertEqual(ledger[0]["status"], "locator_unresolved")

    def test_same_title_unlisted_origin_cannot_match(self):
        _, ledger = compare_candidates([ACT], DATES, [candidate("https://other.test/19")], {})
        self.assertEqual(ledger[0]["status"], "unmapped")

    def test_skipped_day_cannot_be_reported_as_an_empty_publication_listing(self):
        row = {"lane": "federal", "publication_date": "2026-11-10",
               "listing_complete": False, "status": "timeout"}
        with self.assertRaisesRegex(ValueError, "Coverage cells differ"):
            check_coverage(DATES["a"][1], ["federal"], [row])
        with self.assertRaisesRegex(ValueError, "explicit listing outcome"):
            check_coverage([row["publication_date"]], ["federal"], [{**row, "listing_complete": "false"}])

    def test_exact_url_cannot_credit_wrong_day_or_lane(self):
        rows = [candidate("https://example.test/acts/19", publication_date="2026-11-14"),
                candidate("https://example.test/acts/19", lane="mg_state")]
        items, ledger = compare_candidates([ACT], DATES, rows, {})
        self.assertEqual(items, [])
        self.assertEqual([r["status"] for r in ledger], ["wrong_day_or_scope"] * 2)

    def test_same_act_two_sources_counts_once_even_on_different_dates(self):
        rows = [candidate("https://example.test/acts/19"),
                candidate("https://example.test/issue", publication_date="2026-11-11",
                          evidence_locator="Section 3, p. 2, act 19")]
        _, ledger = compare_candidates([ACT], DATES, rows, {})
        matrix = daily_matrix(DATES["a"][1], ["federal"], [ACT], DATES, ledger, [])
        self.assertEqual([r["found"] for r in matrix], [["a"], []])
        self.assertEqual([r["candidate_rows"] for r in matrix], [1, 1])
        self.assertEqual(matrix[1]["territorial_coverage"], "unproven")

    def test_translation_is_bound_to_original_evidence(self):
        row = candidate("https://example.test/issue")
        override = {1: [{"original": {"evidence_url": row["official_url"]},
                        "submitted": {"evidence_url": "https://example.test/acts/19"},
                        "evidence_sha256": "2" * 64}]}
        with self.assertRaisesRegex(ValueError, "no longer identifies"):
            compare_candidates([ACT], DATES, [row], override)

    def test_distinct_acts_on_one_page_have_one_page_but_two_eligible_locators(self):
        url = "https://example.test/issue"
        row = candidate(url, candidate_kind="page_locator", matching_passages=["Act 19", "Act 23"])
        acts = [{"id": name, "geography": "federal", "identifiers": [
            {"url": url, "locator_required": True, "locator": name}]} for name in row["matching_passages"]]
        dates = {a["id"]: DATES["a"] for a in acts}
        overrides = [{"original": {"evidence_url": url}, "submitted": {"evidence_url": url,
                      "evidence_locator": a["id"]}, "passage": a["id"],
                      "evidence_sha256": row["evidence_sha256"]} for a in acts]
        _, ledger = compare_candidates(acts, dates, [row], {1: overrides})
        day, = daily_matrix([row["publication_date"]], ["federal"], acts, dates, ledger, [])
        self.assertEqual((day["candidate_rows"], len(day["found"])), (1, 2))
        overrides[-1]["passage"] = "Act 99"
        with self.assertRaisesRegex(ValueError, "absent from candidate"):
            compare_candidates(acts, dates, [row], {1: overrides})

    def test_signing_date_is_never_used_to_allocate_an_act(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            doc = {"acts": [{"act_date": "2026-11-10", "origins": [{"publication_date": "2026-11-12"}]}]}
            (base / "scope.json").write_text(json.dumps(doc))
            act = {**ACT, "source": {"file": "scope.json", "pointer": "/acts/0"}}
            days = ["2026-11-10", "2026-11-12"]
            self.assertEqual(publication_days([act], base, days), {"a": (days[1], [days[1]])})

    def test_changed_or_missing_archive_is_detected(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            with self.assertRaisesRegex(ValueError, "Incomplete acquisition"):
                acquisition_hashes(base)
            for f in ["freeze.json", "requests.jsonl", "coverage.jsonl", "candidates.jsonl", "one.gz"]:
                (base / f).write_bytes(b"old")
            before = acquisition_hashes(base)
            (base / "one.gz").write_bytes(b"new")
            self.assertNotEqual(before, acquisition_hashes(base))

    def test_failed_probe_and_retried_body_are_part_of_run_cost(self):
        rows = [{"source_id": "diary", "status": 403, "bytes": 400},
                {"source_id": "diary", "status": 200, "bytes": 3200},
                {"source_id": "diary", "error": "timeout"}]
        report = request_cost(rows)
        self.assertEqual((report["requests"], report["body_bytes"]), (3, 3600))
        self.assertEqual(report["by_source"]["diary"]["http_2xx_complete"], 1)
        self.assertIsNone(report["unrelated_bytes"])

    def test_fetching_shared_listing_is_not_credit_for_a_missing_act(self):
        act = {**ACT, "source": {"file": "scope.json", "pointer": "/acts/0"}}
        requests = [{"url": "https://example.test/issue", "status": 200}]
        row, = expected_receipts([act], DATES, [], requests)
        self.assertEqual(row["status"], "missed")
        self.assertEqual(row["exact_alias_requests"][requests[0]["url"]][0]["request_line"], 1)

    def test_disconnected_chain_and_foreign_seed_cannot_justify_acquisition(self):
        rows = [{"source_id": "r", "url": u, "parent": parent} for u, parent in
                [("article", "listing"), ("root", None), ("listing", "root"), ("x", "y"), ("y", "x")]]
        rows.append({"source_id": "other", "url": "wrong", "parent": "listing"})
        self.assertEqual(root_chains([{"id": "r", "url": "root"}], rows),
                         {"seed_count": 1, "seed_requests": ["r"], "unrooted_request_lines": [4, 5, 6]})

    def test_reviewed_conflict_cannot_change_frozen_score_or_invent_a_passage(self):
        cited = candidate("https://example.test/issue", matching_passages=["Third amendment, act 19"])
        expected = [{"id": "a", "lane": "federal", "status": "missed"}]
        exception = {"frozen_id": "a", "candidate_line": 1, "evidence_sha256": cited["evidence_sha256"],
                     "passage": "Third amendment, act 19", "basis": "Frozen locator says fourth"}
        reviewed, = review_presence(expected, DATES, [cited], [exception])
        self.assertEqual((reviewed["status"], reviewed["reviewed_status"]), ("missed", "found_outside_oracle"))
        with self.assertRaisesRegex(ValueError, "Evidence mismatch"):
            review_presence(expected, DATES, [cited], [{**exception, "passage": "Fourth amendment"}])


if __name__ == "__main__":
    unittest.main()
