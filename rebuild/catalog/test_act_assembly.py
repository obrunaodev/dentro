"""Exercise pure act boundary rules with retained-source excerpts and synthetic pages."""

from hashlib import sha256
from pathlib import Path
import unittest

from rebuild.catalog.act_assembly import ActBoundary, NativePage, NativeSource, assemble_acts


def tokens(text):
    return tuple(text.split())


SOURCE = NativeSource('official-diary-fixture', '1' * 64, '2' * 64, '3' * 64, '4' * 64)


class ActAssemblyTests(unittest.TestCase):
    def test_two_authorizations_on_one_retained_diary_page(self):
        # The retained PDF contains both excerpts on printed page 11. The test joins
        # short native excerpts into a fixture and deliberately uses fixture word offsets.
        pdf = Path(__file__).resolve().parents[2] / (
            'docs/verification/dentro-rebuild/evidence/c44-authorization/capture/diary.bin')
        document = sha256(pdf.read_bytes()).hexdigest()
        self.assertEqual(document, 'e7c813c2da10a4ec3e22db95fd782d099bcf55059e894138bf7195782e16d7b5')
        source = NativeSource('official-diary-fixture', '1' * 64, '2' * 64, document, '4' * 64)
        receita_head = tokens('PORTARIA/MGI Nº 5.505, DE 3 DE JULHO DE 2026')
        receita_tail = tokens('Secretaria Especial da Receita Federal do Brasil')
        bcb_head = tokens('PORTARIA MGI Nº 5.508, DE 3 DE JULHO DE 2026')
        bcb_tail = tokens('Banco Central do Brasil, conforme especificado no Anexo a esta Portaria.')
        receita = receita_head + tokens('Art. 1º Fica autorizada a realização de concurso público para o provimento de cento e quarenta e seis cargos no quadro de pessoal da') + receita_tail
        bcb = bcb_head + tokens('Art. 1º Fica autorizada a realização de concurso público para o provimento de cento e setenta cargos no quadro de pessoal do') + bcb_tail
        page = NativePage(1, '5' * 64, '6' * 64, ('ANTERIOR',) + receita + bcb)
        first, second = assemble_acts(source, (page,), (ActBoundary(1, receita_head, 1, receita_tail),
                                                        ActBoundary(1, bcb_head, 1, bcb_tail)))
        self.assertEqual(first.act.source.document_digest, second.act.source.document_digest)
        left, right = first.act.spans[0], second.act.spans[0]
        self.assertEqual((left.start, left.stop, left.words), (1, 1 + len(receita), receita))
        self.assertEqual((right.start, right.stop, right.words), (left.stop, len(page.words), bcb))
        self.assertEqual((right.candidate_id, right.decision_id), (page.candidate_id, page.decision_id))

    def test_reversed_completion_keeps_original_page_order_and_missing_page_holds(self):
        first = NativePage(9, '5' * 64, '6' * 64, tokens('outside start continuation'))
        second = NativePage(10, '7' * 64, '8' * 64, tokens('completion end outside'))
        boundary = ActBoundary(9, ('start',), 10, ('end',))
        (ready,) = assemble_acts(SOURCE, (second, first), (boundary,))
        self.assertEqual([(span.page, span.start, span.stop) for span in ready.act.spans], [(9, 1, 3), (10, 0, 2)])
        (pending,) = assemble_acts(SOURCE, (second,), (boundary,))
        self.assertIsNone(pending.act)
        self.assertEqual(pending.reason, 'native_page_missing')

    def test_overlapping_ambiguous_and_reversed_anchors_hold(self):
        page = NativePage(1, '5' * 64, '6' * 64, tokens('A B repeated C repeated D E'))
        results = assemble_acts(SOURCE, (page,), (ActBoundary(1, ('A',), 1, ('C',)),
                                                   ActBoundary(1, ('B',), 1, ('D',)),
                                                   ActBoundary(1, ('repeated',), 1, ('E',)),
                                                   ActBoundary(1, ('D',), 1, ('A',))))
        self.assertTrue(all(result.act is None for result in results))
        self.assertEqual([result.reason for result in results],
                         ['overlapping_act_boundaries', 'overlapping_act_boundaries',
                          'anchor_missing_or_ambiguous', 'anchors_out_of_order'])

    def test_rejects_duplicate_pages_and_over_budget_text(self):
        page = NativePage(1, '5' * 64, '6' * 64, ('x',))
        bounds = (ActBoundary(1, ('x',), 1, ('y',)),)
        with self.assertRaisesRegex(ValueError, 'Unique native pages'):
            assemble_acts(SOURCE, (page, page), bounds)
        long_page = NativePage(1, '5' * 64, '6' * 64, ('ó' * 512,) * 257)
        with self.assertRaisesRegex(ValueError, 'total byte budget'):
            assemble_acts(SOURCE, (long_page,), bounds)
