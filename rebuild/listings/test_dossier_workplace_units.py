from unittest import TestCase

from rebuild.listings.dossier_workplace_units import resolve_unit_workplaces


class WorkplaceUnitTests(TestCase):
    def test_resolves_only_named_units_of_the_same_issuer_and_state(self):
        rows = [('8','Auditor','Tecnologia da Informação – Ciência de Dados','Órgão Central','MG'),
                ('9','Auditor','Auditoria','Unidade Regional','ES'),
                ('10','Técnico de Informática',None,'Órgão Central','ES')]
        addresses = [('issuer','Órgão Central','Cidade Nova','MG'),
                     ('other','Unidade Regional','Outra Cidade','ES')]
        geography = [('3100001','Cidade Nova','MG'), ('3200002','Outra Cidade','ES')]
        self.assertEqual(resolve_unit_workplaces('issuer',rows,addresses,geography), [
            {'code':'8','title':'Auditor — Tecnologia da Informação – Ciência de Dados','city':'3100001','it':True}])
        self.assertEqual(resolve_unit_workplaces(
            'issuer', rows, addresses+[('issuer','Órgão Central','Cidade Vizinha','MG')], geography), [])
        self.assertEqual(resolve_unit_workplaces(
            'issuer', rows, addresses, geography+[('3100002','Cidade Nova','MG')]), [])
