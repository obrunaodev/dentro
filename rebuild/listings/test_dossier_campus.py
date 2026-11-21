"""Exercise campus changes, reaffirmations and scope preservation across amendments."""

from unittest import TestCase

from rebuild.listings.dossier_campus import resolve_campus


def _campus(name):
    return f'2.11. Lotação: as vagas oferecidas neste Edital serão lotadas no Instituto Público, no Campus {name}.'


class CampusDossierTests(TestCase):
    def setUp(self):
        self.opening = ['2.1. As atribuições do cargo de Professor de Educação Superior são as estabelecidas em lei.',
                        _campus('Campus Antigo')]
        self.first = ('1ª retificação', ['II – Fica alterada a lotação das vagas. Onde se lê: ' +
                                        _campus('Campus Antigo') + ' Leia-se: ' + _campus('Campus Novo')])
        self.second = ('2ª retificação', ['I – Permanecem integralmente inalterados o Anexo I – Quadro Geral de Vagas, '
                                          'inclusive a lotação no Campus Campus Novo.'])
        self.third = ('3ª retificação', ['I – Fica alterado o prazo de inscrições.\n'
                                          'II – Permanecem inalteradas as demais disposições.'])

    def test_ordered_chain_carries_named_role_to_the_new_city(self):
        self.assertEqual(resolve_campus(self.opening, [self.first, self.second, self.third]),
                         ('Professor de Educação Superior', 'campus novo'))

    def test_chain_holds_missing_revision_or_conflicting_previous_city(self):
        with self.assertRaisesRegex(ValueError, 'sequence'):
            resolve_campus(self.opening, [self.first, self.third])
        with self.assertRaisesRegex(ValueError, 'previous operative'):
            resolve_campus(self.opening, [(self.first[0], [self.first[1][0].replace('Campus Antigo','Outro')])])
        self.assertIsNone(resolve_campus(self.opening[1:], []))
