from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from rebuild.catalog.organizer_finality import replay_final_result
from rebuild.catalog.reader_numbered_parent import _ciga_original
from rebuild.listings.range_http import retain
from rebuild.listings.reader_ciga_notices import _party
from rebuild.listings.test_municipal_archive_referrals import pdf


class DatedFinalAttachment(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.root = 'https://banca.exemplo.org.br/'
        self.event = self.root+'concursos/37'
        self.file = self.root+'arquivos/resultado.pdf'
        name = 'Camara de Vereadores de Rio Claro'
        self.heading = 'Concurso Publico 04/2025 '+name
        party = _party('municipal:legislative:42:4200000',name)
        opening = ('<html><body><p>Com execucao tecnico-administrativa da empresa Provas, '
                   'para ocupar vagas de Analista e Contador.</p><p>Inscricoes: '+self.root+'</p></body></html>')
        self.parent = dict(identity=dict(issuer_id=party['institution_id'],kind='edital',
                           identifier='4/2025',signed_on='2025-01-01'),beneficiary=party,references=[],
                           facts={},lifecycle='edital_published',published_on='2025-01-03',
                           source=dict(url='https://diariomunicipal.sc.gov.br/atos/8350',proof_id='c'*64,
                           document_digest=retain(self.directory,opening.encode())))
        self.listing = f'<div><p>{self.heading}</p><a href="{self.event}">Mais detalhes</a></div>'
        self.row = f'<div>13/01/2026 Homologação do Resultado Final <a href="{self.file}">Download</a></div>'
        lines = ['EDITAL DE CONCURSO PUBLICO N. 04/2025','HOMOLOGACAO DO RESULTADO FINAL',
                 'A '+name+', Estado de Santa Catarina, atraves da comissao de acompanhamento',
                 'do concurso publico, no uso de suas atribuicoes legais, e a empresa Provas, torna publico',
                 'a homologacao do resultado final referente ao edital de concurso publico N. 04/2025, conforme segue:',
                 'Analista','Posicao N. Candidato Media Final','1 12345 Fulano 7,5',
                 'Contador','Posicao N. Candidato Media Final','1 54321 Beltrano 8,5',
                 'Rio Claro, 12 de janeiro de 2026.','Maria Silva','Presidente da '+name]
        self.document = pdf(lines)

    def receipt(self, *, listing=None, row=None, heading=None):
        rows = [(self.root,self.listing if listing is None else listing),
                (self.event,'<h1>'+ (self.heading if heading is None else heading)+'</h1>'
                 +(self.row if row is None else row))]
        return dict(pages=[dict(url=u,sha256=retain(self.directory,html.encode())) for u,html in rows],
                    attachment=dict(url=self.file,sha256=retain(self.directory,self.document)))

    def test_complete_signed_pdf_retains_signature_and_distinct_publication_dates(self):
        act = replay_final_result(self.parent,self.receipt(),self.directory)
        self.assertEqual((act['identity']['signed_on'],act['published_on']),('2026-01-12','2026-01-13'))
        self.assertEqual(act['facts']['whole_homologation']['basis'],'all_opening_roles')
        self.assertEqual(act['references'],[self.parent['identity']])
        self.assertEqual(replay_final_result(self.parent,self.receipt(),self.directory),act)

    def test_broken_owner_listing_foreign_event_mixed_rows_and_partial_title(self):
        for receipt in (self.receipt(listing=self.listing.replace('Rio Claro','Rio Verde')),
                        self.receipt(heading=self.heading.replace('04/2025','41/2025')),
                        self.receipt(row=self.row.replace('Resultado Final','Resultado Final PcD')),
                        self.receipt(row=self.row.replace('</div>','<a href="/another">Download</a></div>'))):
            with self.subTest(receipt=receipt), self.assertRaises(ValueError):
                replay_final_result(self.parent,receipt,self.directory)
        r = deepcopy(self.receipt())
        r['pages'][0]['url']='https://outra.exemplo.org.br/'
        with self.assertRaisesRegex(ValueError,'outside'):
            replay_final_result(self.parent,r,self.directory)

    def test_only_verified_ciga_act_paths_can_supply_the_parent(self):
        for url in ('https://diariomunicipal.sc.gov.br/atos/123','https://s3cache.dom.sc.gov.br/atos/a.pdf'):
            self.assertTrue(_ciga_original(url))
        for url in ('https://s3cache.dom.sc.gov.br/outras/a.pdf','https://example.org/atos/123'):
            self.assertFalse(_ciga_original(url))
