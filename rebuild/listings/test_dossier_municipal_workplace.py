"""Accept a municipality only when every attested role has the same explicit area."""

from unittest import TestCase

from rebuild.listings.dossier_municipal_workplace import _AREA, municipal_roles


_HEADER = ('EDITAL: EDITAL 01/2026 publicada em: 13/06/2026. '
           'Administração direta do Poder Executivo do Município de Cidade Nova.')
_CONTROLS = ['ANEXO II', 'Cargo efetivo a ser provido na SME    Licenciatura equivalente da PND',
             'Professor Municipal de Matemática    Matemática', 'ANEXO III']


class MunicipalWorkplaceTests(TestCase):
    def test_role_needs_the_area_column_and_the_same_issuer_city(self):
        opening = {'facts':{'it_role_inventory':{'rows':[
            {'title':'Professor Municipal','specialty':'Matemática','vacancies':4}]}}}
        body = '\n'.join(['ANEXO I', 'Quadro de vagas', f'{"":150}Número de', 'Cargo  Área de Atuação',
                          '', '', '', f'{"":7}'+_AREA, *_CONTROLS])
        self.assertEqual(municipal_roles(opening,[_HEADER],[_HEADER,body],'Cidade Nova'),
                         ['Professor Municipal — Matemática'])
        self.assertIsNone(municipal_roles(opening,[_HEADER],[_HEADER,body],'Cidade Velha'))
        self.assertIsNone(municipal_roles(opening,[_HEADER],[_HEADER,body.replace(_AREA,'a definir')],'Cidade Nova'))
        self.assertIsNone(municipal_roles(opening,[_HEADER],[_HEADER,body.replace('Matemática','História')],'Cidade Nova'))
