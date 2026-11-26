"""Check compound amendment authority, original-parent verification and signed replay."""

from copy import deepcopy
from datetime import date
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import textwrap
from unittest import TestCase, skipUnless

from rebuild.blind.handoff_html import normalized
from rebuild.listings import reader_compound_correction as correction
from rebuild.listings.test_reader_compound_opening import LABEL, TEXT


SCOPE = 'municipal:legislative:42:4200556'
DAY = date(2026, 9, 20)
SOURCE = dict(url='https://diario.example.gov.br/amendment.pdf',document_digest='1'*64,proof_id='2'*64)
UPDATE = """R E T I F I C A Ç Ã O N . º 0 3 – Dispõe da carga horária.
O Presidente da Câmara Legislativa do Município de Exemplo, Estado de Santa Catarina,
no uso de suas atribuições legais, mediante as condições do Edital n.º 07.002/2026, TORNA PÚBLICO o que segue.
Art. 1º Fica RETIFICADO o edital de abertura do Concurso Público em comento.
Exemplo (SC), 19 de setembro de 2026
Assinado digitalmente por
Maria Paula da Silva
Presidente da Câmara Legislativa
"""


def notice(text=UPDATE):
    return correction.inspect(SCOPE, LABEL, text, DAY, SOURCE)


class CompoundCorrectionTests(TestCase):
    def test_numbered_amendment_preserves_hierarchy_and_distinct_act_identity(self):
        first = notice()
        other = notice(UPDATE.replace('07.002', '07.039'))
        self.assertEqual((first.opening,first.identifier,first.parent_signed),
                         ('7.2/2026','3/2026 (Edital 7.2/2026)',None))
        self.assertNotEqual(first.identifier,other.identifier)
        self.assertEqual(first.signed.isoformat(),'2026-09-19')
        self.assertIsNone(notice('EDITAL DE CONVOCAÇÃO Nº 03/2026'))
        explicit = UPDATE.replace('07.002/2026,','07.002/2026, de 15 de setembro de 2026,')
        self.assertEqual(notice(explicit).parent_signed,'2026-09-15')

    def test_require_unique_parent_matching_authority_signature_and_change(self):
        for replacement in (('do Município de Exemplo,','do Município de Outra,'),
                ('Estado de Santa Catarina','Estado de Minas Gerais'), ('(SC)','(MG)'),
                ('19 de setembro','22 de setembro'),('Presidente da Câmara Legislativa\n','Fiscal do contrato\n'),
                ('07.002/2026,','07.002/2026 e do Edital nº 07.012/2026,'),
                ('07.002/2026,','07.002/2026 e do Edital nº 2/2026,'),
                ('carga horária.','suspensão do concurso.'),
                ('Assinado digitalmente por','Retificação nº 02 – Outro ato\nAssinado digitalmente por'),
                ('Fica RETIFICADO','Não fica retificado'),
                ('O Presidente da Câmara','O prestador, com o Presidente da Câmara')):
            with self.subTest(replacement=replacement),self.assertRaises(ValueError):
                notice(UPDATE.replace(*replacement))

    @skipUnless(os.getenv('DENTRO_TEST_DISCOVERY_DSN'), 'isolated PostgreSQL required')
    def test_exact_signed_parent_required_and_rechecked(self):
        import psycopg
        from rebuild.catalog import reader_act_delivery, reader_numbered_parent as parents
        from rebuild.listings.reader_municipal_opening import qualify
        from rebuild.listings.test_municipal_archive_referrals import pdf
        from rebuild.listings.range_http import retain

        lines = [part for line in TEXT.splitlines() for part in textwrap.wrap(normalized(line),72)]
        # Base PDF font encodes ASCII; escaped literal brackets preserve the printed signing locality.
        raw = pdf([re.sub(r'([()])',r'\\\1',s.replace('º','o')) for s in lines])
        with TemporaryDirectory() as tmp, psycopg.connect(os.environ['DENTRO_TEST_DISCOVERY_DSN'],
                autocommit=True) as db, db.transaction(force_rollback=True):
            folder = Path(tmp)
            original = dict(SOURCE,url='https://diario.example.gov.br/original.pdf',document_digest=retain(folder,raw))
            opening = qualify(SCOPE,LABEL,TEXT,date(2026,9,17),original)
            amendment = notice()
            with self.assertRaisesRegex(ValueError,'unresolved_opening_anchor'):
                parents.references(db,amendment)
            stored = reader_act_delivery.publish(db,opening)
            parent = parents.references(db,amendment)
            act = parents.materialize(amendment,parent,folder)
            published = reader_act_delivery.publish(db,act)
            self.assertEqual((published['contest_id'],act['references']),(stored['contest_id'],[opening['identity']]))
            self.assertEqual(reader_act_delivery.publish(db,act)['status'],'replayed')
            mismatch = notice(UPDATE.replace('07.002/2026,','07.002/2026 de 14 de setembro de 2026,'))
            with self.assertRaisesRegex(ValueError,'differs'):
                parents.materialize(mismatch,parent,folder)
            changed = deepcopy(opening)
            changed['identity']['signed_on']='2026-09-14'
            reader_act_delivery.publish(db,changed)
            with self.assertRaisesRegex(ValueError,'Ambiguous'):
                parents.references(db,amendment)
