import unittest

from tools.audit_municipal_listing_scopes import audit, directory, municipal_scope
from tools.audit_external_listings import compare


class MunicipalAuditTests(unittest.TestCase):
    names = directory([{'uf': 'XY', 'name': 'Rio', 'ibge_id': '1100001'},
                       {'uf': 'XY', 'name': 'Rio Grande', 'ibge_id': '1100002'},
                       {'uf': 'XX', 'name': 'Rio', 'ibge_id': '1200001'}])

    def test_prefixes_similar_names_and_official_powers(self):
        self.assertEqual(municipal_scope('Câmara de Rio Grande-XY abre concurso', 'XY', self.names),
                         'municipal:legislative:11:1100002')
        self.assertEqual(municipal_scope('Prefeitura da Estância Turística de Rio', 'XX', self.names),
                         'municipal:executive:12:1200001')
        for text in ('Rio', 'Tribunal de Rio', 'Prefeitura de Rio Grande do Norte',
                     'Câmara de Rio-XX abre concurso'):
            self.assertIsNone(municipal_scope(text, 'XY', self.names))

    def test_two_employers_and_selections_preserve_uncertainty(self):
        url = 'https://www.pciconcursos.com.br/noticias/aviso'
        def article(uf):
            return (f'<div class="ua" id="{uf}"></div><div data-url="{url}"><a href="{url}" '
                    'title="Processo seletivo">Prefeitura de Rio</a></div>')
        states = {'x': 'XX', 'y': 'XY'}
        status = {'municipal:executive:11:1100001': 'missing', 'municipal:executive:12:1200001': 'checked'}
        for raw, expected in [(article('XX'), {'checked': 1}), (article('XY') + article('XX'), {})]:
            raw = raw.encode()
            result = audit('pci', raw, states, self.names, status, compare(raw, 'pci', states, []))
            self.assertEqual(result['counts_by_route_state'], expected)
            if expected:
                self.assertEqual(result['articles'][0]['headline_screen'], 'selection_language')

    def test_compound_headline_fences_even_with_a_singular_short_caption(self):
        url = 'https://www.pciconcursos.com.br/noticias/composto'
        states = {'y':'XY'}
        for title in ('Prefeitura de Rio-XY e Câmara de Rio Grande-XY abrem concursos',
                      'Prefeitura e Câmara de Rio-XY abrem concursos'):
            raw = (f'<div class="ua" id="XY"></div><div data-url="{url}"><a href="{url}" '
                   f'title="{title}">Prefeitura de Rio</a></div>').encode()
            result = audit('pci',raw,states,self.names,{'municipal:executive:11:1100001':'checked'},
                           compare(raw,'pci',states,[]))
            self.assertEqual(result['articles'],[])
            self.assertEqual(result['withheld_counts'],{'multiple_possible_municipal_employers':1})

    def test_absent_matrix_scope_and_unclassified_titles_are_accounted_for(self):
        states = {'y':'XY'}
        raw = '<div class="ua" id="XY"></div>'
        for n,text in enumerate(['Prefeitura de Rio-XY','Prefeitura de Rio que não consta','Universidade Exemplo']):
            href = f'https://www.pciconcursos.com.br/noticias/{n}'
            raw += f'<div data-url="{href}"><a href="{href}">{text}</a></div>'
        data = raw.encode()
        result = audit('pci',data,states,self.names,{},compare(data,'pci',states,[]))
        self.assertEqual(result['withheld_counts'],{'scope_absent_from_matrix':1,
                         'municipal_employer_unresolved':1,'no_explicit_municipal_employer':1})
        self.assertEqual(result['total_articles'],len(result['articles'])+len(result['withheld']))
