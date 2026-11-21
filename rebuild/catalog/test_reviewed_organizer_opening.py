"""Verify that organizer originals must agree with the independent DOU declaration."""

from unittest import TestCase

from .reviewed_organizer_opening import match_declaration


class OrganizerOpeningTest(TestCase):
    def test_matches_publisher_heading_variant_and_truncated_declaration(self):
        heading = 'EDITAL DE CONCURSO PÚBLICO Nº 7/2029'
        issuer = 'Fundação de Pesquisa do Exemplo'
        declaration = (f'{issuer}, torna pública a realização de concurso público para cadastro de reserva '
                       'destinado ao provimento de empregos permanentes em diferentes áreas da fundação.')
        publication = {'title': heading, 'excerpt': f'{heading} {declaration} Disposições preli...'}
        original = f'EDITAL Nº 07/2029\n{declaration}\nDisposições preliminares\n'
        self.assertEqual(match_declaration(publication, original, issuer), '7/2029')
        for changed in (original.replace('07/2029', '08/2029'), original.replace('permanentes', 'temporários'),
                        original + 'EDITAL Nº 8/2029\n'):
            with self.assertRaises(ValueError):
                match_declaration(publication, changed, issuer)
        with self.assertRaises(ValueError):
            match_declaration(publication, original, 'Fundação de Pesquisa')
        with self.assertRaises(ValueError):
            match_declaration({**publication, 'excerpt': f'{heading} {issuer}, concurso público...'}, original, issuer)
