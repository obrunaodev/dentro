from unittest import TestCase

from rebuild.listings.dossier_signature_scope import signed_amendment_prefix


class SignedAmendmentScopeTests(TestCase):
    def test_complete_signed_prefix_excludes_unresolved_gazette_reproduction(self):
        first = 'EDITAL PROGEP Nº 200/2026\nProcesso nº 23117.082706/2025-36\nEDITAL DE RETIFICAÇÃO'
        signature = ('Documento assinado eletronicamente por Responsável. Código verificador 7917848 '
                     'e o código CRC 385A3CB9.\n'
                     'Referência: Processo nº 23117.082706/2025-36 SEI nº 7917848')
        rows = [(1, 'indexed', first, 5), (2, 'indexed', 'Retificação', 5),
                (3, 'indexed', signature, 5), (4, 'indexed', 'Seção 3 ISSN 1677-7069 Nº 214', 5),
                (5, 'vision_pending', 'Diário', 5)]
        self.assertEqual(signed_amendment_prefix(rows, '200/2026'), [first, 'Retificação', signature])
        self.assertIsNone(signed_amendment_prefix(rows, '201/2026'))
        self.assertIsNone(signed_amendment_prefix(
            [rows[0], (2, 'vision_pending', 'Retificação', 4), *rows[2:]], '200/2026'))
        self.assertIsNone(signed_amendment_prefix(
            [*rows[:2], (3, 'indexed', signature.replace('7917848 e', '7917849 e'), 5), *rows[3:]], '200/2026'))
        self.assertIsNone(signed_amendment_prefix(
            [*rows[:3], (4, 'indexed', 'Anexo de lotação', 5), rows[4]], '200/2026'))
