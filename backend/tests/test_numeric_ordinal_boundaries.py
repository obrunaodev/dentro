"""Treat ordinal signs as numeric separators without discarding occurrence counts."""
import unittest
from collections import Counter

from app.document_quality import NUMBER,page_quality
from app.page_validation_proposal import assess_vision_evidence


class OrdinalNumericBoundaryTest(unittest.TestCase):
    def evidence(self,native,candidate):
        prefix='Publicacao oficial com informacoes suficientes sobre cargos e requisitos. '
        return {'native_matches':True,'native':{'page':1,'text':prefix+native},
            'checked':{'page':1,'text':prefix+candidate,'independent_verification':True,
                'verification':{'accepted':True}}}

    def test_number_designator_spacing_and_ordinal_suffixes_preserve_tokens(self):
        for spaced,joined in [('Nº 17','Nº17'),('n.º 42','n.º42'),('Nª 8','Nª8'),
                              ('N° 31','N°31'),('1 º','1º'),('2 ª','2ª')]:
            with self.subTest(spaced=spaced):
                self.assertEqual(NUMBER.findall(spaced),NUMBER.findall(joined))
                self.assertEqual(len(NUMBER.findall(joined)),1)
                result=assess_vision_evidence(self.evidence(spaced,joined))
                self.assertEqual(result['outcome'],'accepted')

    def test_typographic_spacing_does_not_hide_a_repeated_number(self):
        native='Edital Nº 1 e Cargo 1 e Artigo 1º.'
        candidate='Edital Nº1 e Cargo 1 e Artigo 1º.'
        self.assertEqual(Counter(NUMBER.findall(native)),Counter({'1':3}))
        self.assertEqual(Counter(NUMBER.findall(candidate)),Counter({'1':3}))
        self.assertEqual(assess_vision_evidence(self.evidence(native,candidate))['outcome'],'accepted')
        for altered in [candidate.replace('Nº1','Nº'),candidate.replace('Nº1','Nº2'),candidate.replace('Artigo 1º','Artigo 2º')]:
            with self.subTest(altered=altered):
                result=assess_vision_evidence(self.evidence(native,altered))
                self.assertEqual(result['outcome'],'rejected')
                self.assertEqual(result['reason'],'numeric_occurrence_missing')

    def test_single_number_or_changed_ordinal_is_still_required_by_page_quality(self):
        for original,text in [('Edital Nº 17','Edital Nº'),('Artigo 1º','Artigo 2º')]:
            evidence=self.evidence(original,text)
            check=page_quality(evidence['checked'],'vision',evidence['native'])
            self.assertFalse(check['accepted'])
            self.assertEqual(check['reason'],'numeric_evidence_missing')

    def test_numbers_are_not_extracted_from_arbitrary_identifiers(self):
        self.assertEqual(NUMBER.findall('A17 CARGO8 file_2025 X42Y'),[])
        self.assertEqual(NUMBER.findall('01/2025 5000.00 1,5 2.1.3'),['01/2025','5000.00','1,5','2.1.3'])
        self.assertEqual(NUMBER.findall('No17'),[])
