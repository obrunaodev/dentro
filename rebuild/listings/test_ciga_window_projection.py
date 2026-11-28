from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from rebuild.listings.ciga_parent_projection import historical_rows
from rebuild.listings.ciga_window_projection import listing_rows, match_resources, payload_for_day
from rebuild.transport.http import Response
from rebuild.transport.bodies import retain
from rebuild.listings.source_ciga import ciga_html, entity_root, search_url
from rebuild.listings.test_ciga_open_data import ACT, DAY, LISTING, fixture
from rebuild.listings.test_ciga_window import listing


class ProjectionTests(TestCase):
    def test_partial_and_conflicting_records_remain_missing_after_replay(self):
        target=dict(root={'id':'fixture'},url='https://example.gov.br',profile={'adapter':'portal'})
        original=dict(ACT,texto='<body><p>Concurso público para cargo efetivo.</p></body>')
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)
            raw,res,_=fixture({'autopublicacoes':[original]})
            retain(folder,raw)
            url=LISTING['url']; listed={url:LISTING,url+'0':dict(LISTING,id='67890',url=url+'0')}
            items=match_resources(listed,[res],folder)
            self.assertEqual(items,match_resources(listed,[res,res],folder))
            doc=items[url][0]
            self.assertEqual((folder/doc['original_xhtml_sha256']).read_text(),original['texto'])
            self.assertNotEqual(doc['original_xhtml_sha256'],doc['doc_sha256'])
            payload=payload_for_day(target,'a'*64,DAY,listed,items,[res],dict(url='https://example.gov.br',sha256='b'*64))
            self.assertEqual(('partial',1,url+'0'),(payload['state'],len(payload['publications']),payload['gaps'][0]['url']))
            partial=payload_for_day(target,'a'*64,DAY,{url:LISTING},items,[res],
                                    dict(url=res['url'],sha256='b'*64),missing_intervals=['https://example.gov.br/late.zip'])
            self.assertEqual(('partial',1), (partial['state'],len(partial['publications'])))
            altered=dict(original,texto='<body>Conteúdo oficial diferente.</body>')
            raw,other,_=fixture({'autopublicacoes':[altered]})
            retain(folder,raw)
            self.assertEqual({},match_resources(listed,[res,other],folder))

    def test_issuer_window_requires_unchanged_pagination_and_printed_title(self):
        root=entity_root('188'); query=search_url(root,DAY,DAY);url='https://diariomunicipal.sc.gov.br/atos/345'
        with TemporaryDirectory() as tmp:
            folder=Path(tmp);sha=retain(folder,listing('Câmara de Exemplo',DAY,DAY,1,[(345,DAY,'Câmara de Exemplo')]))
            proof=dict(protocol='ciga_complete_window_v1',root=root,issuer='Câmara de Exemplo',start=str(DAY),
                       end=str(DAY),total=1,acts={url:str(DAY)},pages=[dict(url=query,sha256=sha)])
            self.assertTrue(listing_rows(proof,folder)[url]['title'])
            with self.assertRaisesRegex(ValueError,'pagination'):
                listing_rows(dict(proof,pages=[dict(url=root,sha256=sha)]),folder)

    def test_historical_search_never_accepts_another_entity_or_an_unfinished_search(self):
        root=entity_root('144')
        for q,n in [(entity_root('145')+'&q=concurso',None),(root+'&q=concurso','continues')]:
            with self.assertRaisesRegex(ValueError,'historical council search'):
                historical_rows(dict(issuer='Câmara de Exemplo',root=root,query=q,next=n),Path('/unused'))

    def test_duplicate_presentation_classes_only(self):
        raw=b'<input class="date" class="filter" name="q"><h1>Camara</h1>'
        self.assertTrue(ciga_html(Response('https://example.gov.br',raw,200,{})).nodes)
        with self.assertRaisesRegex(ValueError,'duplicate HTML attributes'):
            ciga_html(Response('https://example.gov.br',b'<input name="q" name="scope">',200,{}))
