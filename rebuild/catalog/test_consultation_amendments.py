"""Verify signed event amendments against a contest's archived consultation scope."""

from unittest import TestCase
from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.catalog.consultation_evidence import _scope, amendment_chain_complete, read_passage
from rebuild.catalog.notice_delivery import _notice
from rebuild.catalog import test_official_reader


class ReviewedAmendmentTests(TestCase):
    def setUp(self):
        self.archive = test_official_reader.OfficialReaderTests()
        self.addCleanup(self.archive.doCleanups)
        self.archive.setUp()
        self.db, self.contest = self.archive.connection, self.archive.contest
        self.opening = {'identity': self.archive.identity, 'source': {'url': self.archive.url,
                        'document_digest': self.archive.checksum}, 'lifecycle': 'edital_published',
                        'beneficiary': {'institution_id': self.archive.identity['issuer_id']}}
        self.digest = uuid4().hex + uuid4().hex
        self.url = 'https://organizador.invalid/evento/correcao'
        self.act = _notice(self.opening, {'title': 'Primeira errata', 'source_url': self.url,
                        'published_on': '2026-02-02', 'sha256': self.digest})
        self.db.execute('INSERT INTO dentro_iaia_dossier_body VALUES (%s,150)', (self.digest,))
        self.db.execute('INSERT INTO dentro_iaia_dossier_inventory_origin VALUES (%s,1,1,%s,%s)',
                        (self.contest, self.url, self.digest))
        self.db.execute("""INSERT INTO dentro_iaia_dossier_extraction_document(content_digest,format,state,unit_count)
                        VALUES (%s,'pdf','ready',1)""", (self.digest,))
        self.db.execute("""INSERT INTO dentro_iaia_dossier_extraction_unit(content_digest,unit,state,text_content,decision)
                      VALUES (%s,1,'indexed','Leia-se: até amanhã.','{"literal_verified":true}')""", (self.digest,))

    def scope(self, act, *others):
        snap = {'contest_id': self.contest, 'revision': 1, 'acts': [self.opening, act, *others]}
        self.db.execute('UPDATE dentro_iaia_official_act_snapshot SET snapshot=%s WHERE contest_id=%s',
                        (Jsonb(snap), self.contest))
        primary, _, params = _scope(self.db, self.contest, snap)
        return amendment_chain_complete(self.db, snap, primary, params)

    def test_signed_notice_handoff_verifies_only_its_exact_archived_parent_and_version(self):
        self.assertTrue(self.scope(self.act))
        self.assertEqual(read_passage(self.db, self.contest, self.digest, 1, 1, 50), ('Leia-se: até amanhã.',))
        for changed in ({'references': []},
                        {'references': [self.opening['identity'] | {'identifier': '15/2026'}]},
                        {'identity': self.act['identity'] | {'issuer_id': 'institution:' + 'a' * 64}},
                        {'published_on': '2026-02-04'},
                        {'source': self.act['source'] | {'proof_id': self.archive.checksum}},
                        {'source': self.act['source'] | {'url': self.url + '/nova'}}):
            with self.subTest(fields=list(changed)):
                self.assertFalse(self.scope(self.act | changed))
                self.assertIsNone(read_passage(self.db, self.contest, self.digest, 1, 1, 50))

    def test_shared_edition_cannot_certify_or_supply_amendment_text(self):
        other = self.act | {'identity': self.act['identity'] | {'identifier': 'Outra errata'}}
        self.assertFalse(self.scope(self.act, other))
        self.assertIsNone(read_passage(self.db, self.contest, self.digest, 1, 1, 50))

    def test_new_event_correction_blocks_old_facts_before_acquisition_and_linking(self):
        snapshot = {'contest_id': self.contest, 'revision': 1, 'acts': [self.opening]}
        def complete():
            primary, _, params = _scope(self.db, self.contest, snapshot)
            return amendment_chain_complete(self.db, snapshot, primary, params)

        self.assertTrue(complete())
        self.db.execute("""INSERT INTO dentro_iaia_dossier_inventory_attachment
            (contest_id,generation,observation,tab,page,ordinal,source_url,listing)
            VALUES (%s,1,1,'edital',1,2,%s,'{"title":"Retificação das inscrições"}')""", (self.contest, self.url))
        self.assertFalse(complete())
        self.archive._observe(2, self.archive.checksum)
        self.db.execute("""INSERT INTO dentro_iaia_dossier_inventory_attachment
            (contest_id,generation,observation,tab,page,ordinal,source_url,listing,content_digest,state)
            VALUES (%s,1,2,'edital',1,2,%s,'{"title":"Retificação das inscrições"}',%s,'acquired')""",
                        (self.contest, self.url, self.digest))
        self.assertFalse(complete())
        self.assertTrue(self.scope(self.act))

    def test_unread_or_unproved_blank_pages_block_facts_until_verified(self):
        self.db.execute('UPDATE dentro_iaia_dossier_extraction_document SET unit_count=2 WHERE content_digest=%s',
                        (self.digest,))
        self.assertFalse(self.scope(self.act))
        self.db.execute("""INSERT INTO dentro_iaia_dossier_extraction_unit(content_digest,unit,state,decision)
                           VALUES (%s,2,'blank','{}')""", (self.digest,))
        self.assertFalse(self.scope(self.act))
        self.db.execute("""UPDATE dentro_iaia_dossier_extraction_unit SET decision='{"all_pixels_white":true}'
                           WHERE content_digest=%s AND unit=2""", (self.digest,))
        self.assertTrue(self.scope(self.act))
        self.db.execute("""UPDATE dentro_iaia_dossier_extraction_unit SET decision='{"literal_verified":false}'
                           WHERE content_digest=%s AND unit=1""", (self.digest,))
        self.assertFalse(self.scope(self.act))
