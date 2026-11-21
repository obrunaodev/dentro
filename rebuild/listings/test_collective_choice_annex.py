from unittest import TestCase

from rebuild.listings.collective_choice_annex import choice_units


class CollectiveChoiceAnnexTests(TestCase):
    def test_annex_changes_reset_region_and_hide_candidate_fields(self):
        pages = [
            """ANEXO I
ESCOLHA DE LOTAÇÃO
ANALISTA COM FORMAÇÃO EM FISIOTERAPIA
. Sudeste I .Pessoa Exemplo .000000000001 .AC .1 .1ª .APS Cidade A
.Pessoa Exemplo .000000000002 .AC .2 .Não fez escolha .APS Cidade B
.Pessoa Exemplo .000000000003 .AC .3 .Não fez escolha .A definir
Este documento pode ser verificado no endereço eletrônico""",
            """.Pessoa Exemplo .000000000006 .AC .3 .1ª .APS Cidade D
. Região Não Qualificada .Pessoa Exemplo .000000000007 .AC .4 .1ª .APS Cidade E
.Pessoa Exemplo .000000000008 .AC .5 .1ª .APS Cidade F
ANEXO II
ESCOLHA DE LOTAÇÃO
LOTAÇÃO
ANALISTA COM FORMAÇÃO EM SERVIÇO SOCIAL
.Pessoa Exemplo .000000000004 .AC .1 .1ª .APS Cidade Indevida
. Sudeste II .Pessoa Exemplo .000000000005 .AC .1 .1ª .APS Cidade C""",
        ]
        self.assertEqual(choice_units(pages, ['Sudeste I', 'Sudeste II']), [
            ('analista', 'fisioterapia', 'sudeste i', 'cidade a'),
            ('analista', 'fisioterapia', 'sudeste i', 'cidade b'),
            ('analista', 'fisioterapia', 'sudeste i', 'cidade d'),
            ('analista', 'servico social', 'sudeste ii', 'cidade c'),
        ])
