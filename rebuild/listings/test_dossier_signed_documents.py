"""Exercise role scope and replay of exact signed PDFs into the existing page queue."""

import os
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from rebuild.catalog.test_availability_wire import opening_snapshot
from rebuild.institutions.source import digest
from rebuild.listings.dossier_role_workplaces import _amended_roles, _findings, _locations
from rebuild.listings.dossier_signed_documents import documents


_OPENING = """FUNÇÃO: ANALISTA DE SISTEMAS
LOCAIS DAS VAGAS(CR): Resende/RJ

FUNÇÃO: ENGENHEIRO DE MINAS
LOCAIS DAS VAGAS (CR): Caldas/MG
"""
_AMENDMENT = """NO ANEXO II - SALÁRIOS, ATRIBUIÇÕES, SUMÁRIO DE TAREFAS E LOCAIS DAS VAGAS
Onde se lê:
FUNÇÃO: ENGENHEIRO DE MINAS
REQUISITOS: Formação A
Leia-se:
FUNÇÃO: ENGENHEIRO DE MINAS
REQUISITOS: Formação B
Os demais itens do edital permanecem mantidos.
"""


class SignedDossierTests(TestCase):
    def test_current_role_matches_require_the_opening_and_known_amendment_scope(self):
        class Geography:
            def execute(self, _sql):
                return SimpleNamespace(fetchall=lambda: [('Resende', 'RJ', '3304201'),
                                                        ('Caldas', 'MG', '3110301')])

        self.assertEqual(_amended_roles(_AMENDMENT), {'engenheiro de minas'})
        findings = _findings(Geography(), _OPENING, [_AMENDMENT])
        self.assertEqual([(row['title'], row['city'], row['it']) for row in findings],
                         [('ANALISTA DE SISTEMAS', '3304201', True)])
        conflicting = _AMENDMENT.replace('REQUISITOS: Formação B', 'LOTAÇÃO: Caldas/MG')
        with self.assertRaisesRegex(ValueError, 'may change workplace'):
            _findings(Geography(), _OPENING, [conflicting])
        with self.assertRaisesRegex(ValueError, 'Repeated opening role'):
            _locations(_OPENING + _OPENING)

    def test_signed_acts_include_extensionless_openings_but_skip_other_notices(self):
        opening = opening_snapshot()['acts'][0]
        original = {**opening, 'source': {**opening['source'], 'url': 'https://orgao.gov.br/download?file=123'}}
        amendment = {**original, 'identity': {**original['identity'], 'kind': 'publicacao',
                     'identifier': '2ª Retificação'}, 'lifecycle': None}
        result = {**amendment, 'identity': {**amendment['identity'], 'identifier': 'Resultado'}}
        self.assertEqual(documents({'acts': [original, amendment, result]}), [original, amendment])

    def test_signed_pdf_enrollment_replays_and_export_requires_indexed_page(self):
        dsn = os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN')
        if not dsn:
            self.skipTest('isolated PostgreSQL test DSN is required')
        import psycopg

        from pathlib import Path
        from rebuild.catalog.act_delivery import publish_act
        from rebuild.listings.dossier_analysis import approved_passage
        from rebuild.listings.dossier_signed_documents import enroll, recover_pdf

        pdf = b'%PDF-fixture'
        checksum = digest(pdf)
        act = opening_snapshot()['acts'][0]
        act['facts']['dou_listing_url'] = 'https://diario.gov.br/edicao/aviso-123'
        act['source'].update(url='https://orgao.gov.br/download?file=123', document_digest=checksum)
        with psycopg.connect(dsn, autocommit=True) as db, db.transaction(force_rollback=True):
            contest = publish_act(db, act)['contest_id']
            writes = []
            storage = SimpleNamespace(read=lambda _: pdf, ensure=writes.append)
            with TemporaryDirectory() as directory:
                replacement = Path(directory, 'copy.pdf')
                replacement.write_bytes(b'%PDF-wrong')
                with self.assertRaisesRegex(ValueError, 'does not match'):
                    recover_pdf(db, contest, storage, replacement)
                self.assertEqual(writes, [])
                replacement.write_bytes(pdf)
                self.assertEqual(recover_pdf(db, contest, storage, replacement), checksum)
                self.assertEqual(writes, [pdf])
            for _ in range(2):
                self.assertEqual([value for _, value in enroll(db, contest, storage, Path('.'))], [checksum])
            self.assertEqual(db.execute('SELECT count(*) FROM dentro_iaia_dossier_inventory_origin '
                                        'WHERE contest_id=%s', (contest,)).fetchone(), (1,))
            db.execute("""INSERT INTO dentro_iaia_dossier_extraction_unit (content_digest,unit,state,text_content)
                VALUES (%s,1,'vision_pending','texto'),(%s,2,'indexed','texto validado')""", (checksum, checksum))
            self.assertIsNone(approved_passage(db, contest, checksum, 1, 1))
            self.assertIsNone(approved_passage(db, contest, checksum, 2, 1))
            db.execute("""UPDATE dentro_iaia_dossier_extraction_unit SET decision='{"literal_verified":true}'
                WHERE content_digest=%s AND unit=2""", (checksum,))
            self.assertEqual(approved_passage(db, contest, checksum, 2, 1), ('texto validado',))
