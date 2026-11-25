import os
from unittest import TestCase, skipUnless

from rebuild.listings.national_demand import enqueue, seed_pairs


class DemandTests(TestCase):
    def test_preserves_powers_and_never_invents_a_route_for_a_missing_lead(self):
        city, chamber, state, federal = ("municipal:executive:31:3106200", "municipal:legislative:31:3106200",
                                         "state:legislative:31:-", "federal:independent:-:-")
        roots = [{"scopes": [federal], "organization_scopes": [], "publisher_caption": "Diário"}]
        pairs = list(seed_pairs([city, chamber, state, federal], roots, {city, state}.__contains__, set().__contains__))
        self.assertEqual(pairs, [(city, "orgao"), (city, "diario"), (chamber, "orgao"),
                                 (chamber, "diario"), (state, "orgao"), (state, "diario"), (federal, "diario")])

    @skipUnless(os.environ.get("DENTRO_TEST_DISCOVERY_DSN"), "Isolated PostgreSQL required")
    def test_enrollment_reuses_existing_evidence_and_pending_requests(self):
        import psycopg
        from datetime import date
        from rebuild.listings.source_url_registry import _record
        key = "state:executive:31:-"
        url = "https://publisher.example.gov.br/"
        with (psycopg.connect(os.environ["DENTRO_TEST_DISCOVERY_DSN"], autocommit=True) as db,
              db.transaction(force_rollback=True)):
            _record(db, [key], "diario", "first", date.today(), url, {"root": url})
            pairs = [(key, "orgao"), (key, "diario"), (key, "orgao")]
            self.assertEqual(enqueue(db, pairs), {"orgao": 1})
            self.assertEqual(enqueue(db, pairs), {})

    @skipUnless(os.environ.get("DENTRO_TEST_DISCOVERY_DSN"), "Isolated PostgreSQL required")
    def test_cached_portal_rejects_tampered_body_and_superseded_proof(self):
        from datetime import date, timedelta
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import psycopg
        from rebuild.listings.range_http import retain
        from rebuild.listings.source_discovery_worker import _cached_portal
        from rebuild.listings.source_url_registry import _record
        scope, url = "municipal:executive:31:3106200", "https://example.mg.gov.br/"
        with (psycopg.connect(os.environ["DENTRO_TEST_DISCOVERY_DSN"], autocommit=True) as db,
              db.transaction(force_rollback=True), TemporaryDirectory() as tmp):
            folder = Path(tmp)
            checksum = retain(folder, b"official portal")
            proof = {"root_sha256": checksum, "verification": "official_directory_and_live_portal"}
            _record(db, [scope], "orgao", "stable-route", date.today()-timedelta(days=1), url, proof)
            self.assertEqual(_cached_portal(db, scope, folder), proof)
            (folder/checksum).write_bytes(b"altered")
            self.assertIsNone(_cached_portal(db, scope, folder))
            (folder/checksum).write_bytes(b"official portal")
            _record(db, [scope], "orgao", "stable-route", date.today(), url+"new", {"verification":"another"})
            self.assertIsNone(_cached_portal(db, scope, folder))
