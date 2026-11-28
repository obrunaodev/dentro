"""Exercise CIGA result totals, ambiguous rows and date-window pagination."""
from datetime import date,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase

from rebuild.listings import ciga_window,source_ciga
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response


def listing(label, start, end, total, rows, following=None):
    stamp=start.strftime('%d/%m/%Y')
    dates=(f'<li>Data: {stamp}</li>' if start==end else
           f'<li>A partir de: {stamp}</li><li>Até: {end.strftime("%d/%m/%Y")}</li>')
    body=(f'<h1>{label}</h1><p class="quiet">Foram encontradas {total} publicações para a seguinte pesquisa:</p>'
          f'<ul id="listaConsulta"><li>Entidade: {label}</li>{dates}<li>Contendo os termos: *:*</li></ul>')
    if not rows:
        body+='<strong>Não encontramos nenhum resultado para sua consulta.</strong>'
    for identity,day,entity in rows:
        body+=(f'<h4><a href="/atos/{identity}">Aviso</a></h4><span class="quiet">N.º {identity} - '
               f'{day.strftime("%d/%m/%Y")} - Edital - {entity}</span>')
    if following:body+=f'<ul><li class="next"><a href="{following.replace("&","&amp;")}">Próxima</a></li></ul>'
    return body.encode()


class PublisherWindow(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory();self.addCleanup(tmp.cleanup);self.folder=Path(tmp.name)
        self.start=date(2025,11,1);self.end=self.start+timedelta(days=2);self.label='Câmara de Exemplo'
        self.root=source_ciga.entity_root('112')
        self.query=source_ciga.search_url(self.root,self.start,self.end)
        self.next=self.query+'&AtoASolrDocument_page=2'
        self.target=dict(url=self.root,profile=dict(entity_id='112',entity_label=self.label,hosts=['diariomunicipal.sc.gov.br']))

    def read(self,pages):
        def http(url,*args,**kwargs):return Response(url,b'issuer' if url==self.root else pages[url],200,{})
        fetch=OfficialFetch(self.root,self.target['profile'],self.folder,time.monotonic()+10,network=http)
        return ciga_window.inspect(self.target,self.start,self.end,fetch)

    def test_counts_all_verified_dated_rows_before_accepting_an_empty_date(self):
        first=listing(self.label,self.start,self.end,2,[(123,self.start,self.label)],self.next)
        last=listing(self.label,self.start,self.end,2,[(321,self.end,self.label)])
        proof=self.read({self.query:first,self.next:last})
        self.assertEqual(proof['acts'],{source_ciga.ROOT+'atos/123':str(self.start),source_ciga.ROOT+'atos/321':str(self.end)})
        self.assertEqual(proof['requests'],3)
        for item in proof['pages']:self.assertTrue((self.folder/item['sha256']).is_file())

    def test_unqualified_results_and_filters_never_establish_empty_dates(self):
        row=(123,self.start,self.label)
        ok=listing(self.label,self.start,self.end,1,[row])
        zero=listing(self.label,self.start,self.end,0,[])
        for case,raw in {
            'lost page':listing(self.label,self.start,self.end,2,[row]),
            'duplicate row':listing(self.label,self.start,self.end,2,[row,row]),
            'foreign issuer':listing(self.label,self.start,self.end,1,[(123,self.start,'Outra')]),
            'out of bounds':listing(self.label,self.start,self.end,1,[(123,self.start-timedelta(days=1),self.label)]),
            'implicit empty':zero.replace('Não encontramos'.encode(),b'...'),
            'stray row':ok+b'<h4><a href="/atos/77">other</a></h4>',
            'misleading category':zero.replace(b'</ul>',b'<li>Categoria: Concursos</li></ul>'),
            'redirected pagination':listing(self.label,self.start,self.end,2,[row],self.next+'&categoria=Concursos'),
            'truncated results':ok.replace(b'1 publica',b'9 publica'),
            'different dates':ok.replace(b'03/11/2025',b'04/11/2025'),
        }.items():
            with self.subTest(case=case),self.assertRaises(ValueError):self.read({self.query:raw})
        for case,last in [('repeat',listing(self.label,self.start,self.end,2,[row])),
                          ('changed total',listing(self.label,self.start,self.end,3,[(321,self.end,self.label)]))]:
            with self.subTest(case=case),self.assertRaises(ValueError):
                self.read({self.query:listing(self.label,self.start,self.end,2,[row],self.next),self.next:last})

    def test_daily_fallback_only_certifies_the_exact_complete_day(self):
        from rebuild.listings.range_ciga import scan

        day = self.start
        query = source_ciga.search_url(self.root, day, day)
        following = query + '&AtoASolrDocument_page=2'
        row = (123, day, self.label)
        empty = listing(self.label, day, day, 0, [])
        cases = (
            ({query: empty}, None, False),
            ({query: empty.replace(b'</ul>', b'<li>Categoria: Concursos</li></ul>')}, 'exact issuer', False),
            ({query: listing(self.label, day, day, 2, [row])}, 'Pagination ended', True),
            ({query: listing(self.label, day, day, 2, [row], following),
              following: listing(self.label, day, day, 2, [row])}, 'duplicated across pages', True),
        )
        for pages, expected_gap, has_located_act in cases:
            with self.subTest(reason=expected_gap):
                requested = []
                def network(url, *args, **kwargs):
                    requested.append(url)
                    return Response(url, pages.get(url, b'<html></html>'), 200, {})
                until = time.monotonic() + 10
                fetch = OfficialFetch(self.root, self.target['profile'], self.folder, until, network=network)
                result = scan(self.root, day, fetch, self.target['profile'], until)
                coverage, = result['archive_coverage']
                self.assertEqual(source_ciga.ROOT + 'atos/123' in requested, has_located_act)
                if expected_gap is None:
                    self.assertEqual(result['gaps'], [])
                    self.assertIsNone(coverage['next_url'])
                else:
                    self.assertTrue(any(expected_gap in gap['reason'] for gap in result['gaps']))
                    self.assertIn(coverage['next_url'], pages)

    def test_partial_daily_pages_preserve_every_independently_identified_act_once(self):
        from rebuild.listings.range_ciga import scan

        day = self.start
        query = source_ciga.search_url(self.root, day, day)
        second = query + '&AtoASolrDocument_page=2'
        third = query + '&AtoASolrDocument_page=3'
        def row(number):
            return (number, day, self.label)
        bodies = {
            query: listing(self.label, day, day, 3, [row(123)], second),
            second: listing(self.label, day, day, 3, [row(123), row(456), (777, day, 'Outra Câmara')], third),
            third: listing(self.label, day, day, 3, [row(789)]),
        }
        requested = []
        def network(url, *args, **kwargs):
            requested.append(url)
            return Response(url, bodies.get(url, b'<html></html>'), 200, {})
        until = time.monotonic() + 10
        fetch = OfficialFetch(self.root, self.target['profile'], self.folder, until, network=network)
        result = scan(self.root, day, fetch, self.target['profile'], until)
        originals = [url for url in requested if url.startswith(source_ciga.ROOT + 'atos/')]
        self.assertEqual(originals, [source_ciga.ROOT + 'atos/' + str(n) for n in (123, 456, 789)])
        self.assertEqual(result['archive_coverage'][0]['next_url'], second)
        self.assertTrue(any(gap['url'] == second for gap in result['gaps']))
