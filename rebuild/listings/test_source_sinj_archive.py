"""Check dynamic archive selection and protect against mismatched edition covers."""
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase
from urllib.parse import parse_qs, urlsplit

from rebuild.institutions.source import digest
from rebuild.listings.range_http import Response
from rebuild.listings.source_sinj_archive import qualify, scan


class SinjArchiveTests(TestCase):
    def test_follows_advertised_month_and_checks_the_pdf_cover(self):
        directory = 'https://archive.example.gov.br/sinj/index'
        identity = '748a5fa4-2778-41b9-ac16-ea2218e95406'
        html = (b'var tiposDeFonte = {"results":[{"nm_tipo_fonte":"DODF","ch_tipo_fonte":"7"}]};\n'
                b'sUrl: "./ashx/DiarioConsulta.ashx?legacy=1"\n'
                b'<a href="./BaixarArquivoDiario.aspx?id_file=dynamic">')
        hit = {'nm_tipo_fonte':'DODF','nm_tipo_edicao':'Normal','dt_assinatura':'12/12/2025','nr_diario':7,
               'arquivos':[{'arquivo_diario':{'id_file':identity,'filename':'Edição Íntegra.pdf'}}]}
        rows = json.dumps({'hits':{'total':1,'hits':[{'fields':{'partial':[hit]}}]}}).encode()

        def fetch(url, _deadline):
            parsed = urlsplit(url)
            query = parse_qs(parsed.query)
            if url == directory:
                raw = html
            elif parsed.path.endswith('DiarioConsulta.ashx'):
                self.assertEqual((query['ano'],query['mes'],query['ch_tipo_fonte']),(['2025'],['12'],['7']))
                raw = rows
            else:
                self.assertEqual(query,{'id_file':[identity]})
                raw = b'%PDF-1.4 fixture'
            return Response(url,raw,200,{})

        with TemporaryDirectory() as temporary:
            config = {'url':directory,'journal':'DODF','masthead':'Brasília - DF'}
            window = {'today':date(2025,12,13)}
            proof = qualify(config,Path(temporary),monotonic()+10,fetch,**window,
                            extract=lambda *_:['Edição Nº 7 Brasília - DF, 12 de dezembro de 2025'])
            self.assertEqual((proof['number'],proof['date']),(7,'2025-12-12'))
            self.assertEqual(proof['index_sha256'],digest(rows))
            with self.assertRaisesRegex(ValueError,'edition_cover_mismatch'):
                qualify(config,Path(temporary),monotonic()+10,fetch,**window,
                        extract=lambda *_:['Edição Nº 8 Brasília - DF, 12 de dezembro de 2025'])

    def test_range_keeps_regular_and_extra_editions(self):
        directory = 'https://archive.example.gov.br/sinj/index'
        html = (b'var tiposDeFonte = {"results":[{"nm_tipo_fonte":"DODF","ch_tipo_fonte":"7"}]};\n'
                b'sUrl: "./ashx/DiarioConsulta.ashx?legacy=1"\n'
                b'<a href="./BaixarArquivoDiario.aspx?id_file=dynamic">')
        entries = []
        for number, kind, name in ((7,'Normal','Íntegra'),(8,'Extra','Edição Extra A')):
            identity = f'748a5fa4-2778-41b9-ac16-ea2218e9540{number}'
            entries.append({'fields':{'partial':[{'nm_tipo_fonte':'DODF','nm_tipo_edicao':kind,
                'dt_assinatura':'12/12/2025','nr_diario':number,
                'arquivos':[{'arquivo_diario':{'id_file':identity,'filename':name+'.pdf'}}]}]}})
        rows = json.dumps({'hits':{'total':2,'hits':entries}}).encode()

        def fetch(url, deadline):
            if url == directory:
                return Response(url,html,200,{})
            query = parse_qs(urlsplit(url).query)
            raw = rows if 'ano' in query else query['id_file'][0][-1].encode()
            return Response(url,raw,200,{})

        with TemporaryDirectory() as temporary:
            config = {'url':directory,'journal':'DODF','masthead':'Brasília - DF'}
            day = date(2025,12,12)
            results = list(scan(config,Path(temporary),monotonic()+10,fetch,(day,day),
                                extract=lambda raw,_: [f'Nº {raw.decode()} Brasília - DF, 12 de dezembro de 2025']))
            self.assertEqual([(proof['number'],proof['edition_type']) for proof,_ in results],
                             [(7,'Normal'),(8,'Extra')])

    def test_generic_sole_pdf_requires_exact_reviewed_filename(self):
        from rebuild.listings.source_sinj_archive import _editions

        day = date(2026, 11, 19)
        identity = '748a5fa4-2778-41b9-ac16-ea2218e95406'
        hit = {'nm_tipo_fonte': 'Gazette', 'nm_tipo_edicao': 'Normal', 'dt_assinatura': '19/11/2026',
               'nr_diario': 170, 'arquivos': [{'arquivo_diario': {
                   'id_file': identity, 'filename': 'Diario_O_2026_170.pdf'}}]}
        raw = lambda: json.dumps({'hits': {'total': 1, 'hits': [{'fields': {'partial': [hit]}}]}})
        pattern = 'Diario_O_{year}_{number}.pdf'
        self.assertEqual(_editions(raw(), 'Gazette', day, day, regular_filename=pattern),
                         {day: {(170, identity, 'Normal')}})
        hit['arquivos'][0]['arquivo_diario']['filename'] = 'Diario_O_2026_171.pdf'
        with self.assertRaisesRegex(ValueError, 'edition_file_unqualified'):
            _editions(raw(), 'Gazette', day, day, regular_filename=pattern)
