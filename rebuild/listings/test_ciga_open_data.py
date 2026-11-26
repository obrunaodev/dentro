"""Check that CIGA bulk evidence has the same scope and identity as the official search."""
from copy import deepcopy
from datetime import date
from io import BytesIO
import json
from unittest import TestCase
from zipfile import ZipFile

from rebuild.institutions.source import digest
from rebuild.listings.ciga_open_data import DOM, ORIGIN, archive_rows, resources, verify_act


DAY = date(2025, 6, 20)
FILENAME = 'cigadados_publicacoes_2025_06_20_0000_1159.zip'
ISSUE = 'http://edicao.dom.sc.gov.br/2025/06/1111_edicao_22_123_assinada.pdf#page=806'
XHTML = '<html><head><title>UI</title></head><body><p>Cargo <b>técnico</b></p><p>R$ 900</p></body></html>'
ACT = {'codigo':'6789','data':'2025-06-20 10:31:59','titulo':'Edital A', 'entidade':'Câmara de Exemplo',
       'link':DOM+'/?q=id:6789','texto':XHTML,'url':DOM+'/arquivosbd/atos/2025/06/321_arquivo.pdf'}
LISTING = {'date':str(DAY),'id':'6789','url':DOM+'/atos/6789','title':'Edital A','issuer':'Câmara de Exemplo',
           'listing_sha256':'a'*64}


def fixture(group, count=1):
    out=BytesIO()
    with ZipFile(out,'w') as z:
        z.writestr('publicacoes_de_2025_06_20_0000_1159.json', json.dumps(group))
    raw=out.getvalue()
    part={'id':'resource','url':ORIGIN+'/dataset/pkg/resource/resource/download/'+FILENAME,'size':len(raw),
          'format':'ZIP','name':f'Publicações de 20/06/2025 entre 00:00 e 11:59 ({count})'}
    pkg={'id':'pkg','organization':{'name':'ciga'},'groups':[{'name':'diario-oficial-dos-municipios-ciga-diario'}],
         'url':DOM,'resources':[part]}
    r,=resources(pkg, DAY, DAY)
    return raw,{**r,'sha256':digest(raw)},pkg


class CigaArchiveTests(TestCase):
    def test_exact_text_and_per_record_xhtml_are_reproducible(self):
        raw,r,_=fixture({'autopublicacoes':[ACT]})
        proof=verify_act(LISTING,r,raw)
        self.assertEqual(proof['text'],'Cargo técnico\nR$ 900')
        self.assertEqual(proof['original_xhtml_sha256'],digest(XHTML.encode()))
        self.assertEqual(proof['original_url'],ACT['url'])
        self.assertEqual(proof['resource_sha256'],digest(raw))
        self.assertEqual(proof,verify_act(LISTING,r,raw))

    def test_row_identity_must_match_listing(self):
        raw,r,_=fixture({'autopublicacoes':[ACT]})
        for key,value in {'date':'2025-06-21','issuer':'Outra Câmara','title':'Edital B','id':'6790','url':DOM+'/atos/67'}.items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify_act({**LISTING,key:value},r,raw)

    def test_identical_exclusive_copies_share_content_and_disagreeing_copies_are_held(self):
        issue={'url':ISSUE,'data':'20/06/2025','atos':[ACT]}
        key='edicoes_ordinarias_exclusivas'
        raw,r,_=fixture({key:[issue,issue]},2)
        self.assertEqual(verify_act(LISTING,r,raw)['edition_url'],ISSUE.replace('http:','https:').split('#')[0])
        other=deepcopy(issue); other['atos'][0]['texto']=XHTML.replace('900','990')
        raw,r,_=fixture({key:[issue,other]},2)
        with self.assertRaisesRegex(ValueError,'unambiguous'):
            verify_act(LISTING,r,raw)

    def test_digest_count_and_resource_origin_must_match(self):
        raw,r,pkg=fixture({'autopublicacoes':[ACT]})
        for changed in (dict(r,count=2),dict(r,sha256='1'*64),dict(r,size=len(raw)+1)):
            with self.assertRaises(ValueError): list(archive_rows(changed,raw))
        pkg['resources'][0]['url']='https://example.org/download/'+FILENAME
        with self.assertRaises(ValueError): list(resources(pkg,DAY,DAY))

    def test_official_historical_root_alias_is_exact(self):
        _, _, pkg = fixture({'autopublicacoes': [ACT]})
        pkg['url'] = 'https://www.diariomunicipal.sc.gov.br/'
        self.assertEqual(len(list(resources(pkg, DAY, DAY))), 1)
        old = 'https://www.diariomunicipal.sc.gov.br'
        source = dict(ACT, link=ACT['link'].replace(DOM, old), url=ACT['url'].replace(DOM, old))
        raw, resource, _ = fixture({'autopublicacoes': [source]})
        self.assertEqual(verify_act(LISTING, resource, raw)['original_url'], source['url'])
        for wrong in ['https://www.diariomunicipal.sc.gov.br.example', 'http://diariomunicipal.sc.gov.br']:
            pkg['url'] = wrong
            with self.assertRaises(ValueError):
                list(resources(pkg, DAY, DAY))

    def test_extra_edition_and_null_exclusive_slot_still_reconcile_to_count(self):
        issue = {'url': ISSUE.replace('_edicao_', '_edicao_EXTRA_'), 'data': '20/06/2025', 'atos': [ACT]}
        data = {'edicao_ordinaria': issue, 'edicoes_ordinarias_exclusivas': [None]}
        raw, resource, _ = fixture(data)
        self.assertIn('_edicao_EXTRA_', verify_act(LISTING, resource, raw)['edition_url'])
        with self.assertRaisesRegex(ValueError, 'archive count'):
            list(archive_rows(dict(resource, count=2), raw))
        raw, resource, _ = fixture({'autopublicacoes': [ACT], 'edicao_ordinaria': []})
        self.assertEqual(verify_act(LISTING, resource, raw)['act_id'], ACT['codigo'])

    def test_no_text_from_metadata_hidden_content_or_truncated_body(self):
        for content, expected in [('<html><head>edital</head><body><script>x</script><img src="x"/></body></html>', ''),
                                  ('<html><body>something',None)]:
            raw,r,_=fixture({'autopublicacoes':[dict(ACT,texto=content)]})
            if expected is None:
                with self.assertRaisesRegex(ValueError,'complete document'):
                    verify_act(LISTING,r,raw)
            else:
                self.assertEqual(verify_act(LISTING,r,raw)['text'],expected)

    def test_foreign_original_and_wrong_publication_interval_are_held(self):
        for change in [{'url':'https://example.com/arquivo.pdf'}, {'data':'2025-06-20 16:00:00'}]:
            raw,r,_=fixture({'autopublicacoes':[dict(ACT,**change)]})
            with self.assertRaisesRegex(ValueError,'interval mismatch'):
                verify_act(LISTING,r,raw)


class CigaBulkCaptureTests(TestCase):
    def test_package_discovery_and_replay_reuses_verified_local_resource(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from rebuild.listings.ciga_open_data_capture import capture

        raw, resource, package = fixture({'autopublicacoes': [ACT]})
        package.update(name='monthly-ciga-test', title='Publicações de 06/2025')
        requested = []

        def fetch(url, limit):
            requested.append(url)
            if url == resource['url']:
                return raw
            if '/package_search?' in url:
                response = {'count': 1, 'results': [package]}
            else:
                self.assertIn('/package_show?id=monthly-ciga-test', url)
                response = package
            return json.dumps({'success': True, 'result': response}).encode()

        with TemporaryDirectory() as folder:
            directory = Path(folder)
            receipt = capture(DAY, DAY, directory, fetch=fetch)
            self.assertEqual(requested.count(resource['url']), 1)
            self.assertEqual((directory / receipt['resources'][0]['sha256']).read_bytes(), raw)
            self.assertEqual(capture(DAY, DAY, directory, cached=receipt['resources'], fetch=fetch), receipt)
            self.assertEqual(requested.count(resource['url']), 1)
            (directory / receipt['resources'][0]['sha256']).write_bytes(b'broken cache')
            with self.assertRaisesRegex(ValueError, 'integrity verification'):
                capture(DAY, DAY, directory, cached=receipt['resources'], fetch=fetch)


class CigaBinaryTests(TestCase):
    def test_each_original_redirect_is_charged_and_non_pdf_is_withheld(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from time import monotonic
        from rebuild.listings.ciga_open_data_binary import acquire_original
        from rebuild.listings.range_http import Response

        raw, resource, _ = fixture({'autopublicacoes': [ACT]})
        original = ACT['url']
        target = original.replace(DOM + '/arquivosbd', 'https://s3cache.dom.sc.gov.br')
        data = b'%PDF-1.6 fake test body\n%%EOF'
        ledger = []

        class Governor:
            def _request(self, network, url, method, body, headers, size, deadline):
                ledger.append(url)
                return network(url)

        def network(url):
            if url == original:
                return Response(url, b'', 302, {'location':target})
            return Response(url, data, 200, {})

        with TemporaryDirectory() as d:
            folder = Path(d)
            args = (Governor(), LISTING, resource, raw, folder)
            result = acquire_original(*args, deadline=monotonic()+20, network=network)
            self.assertEqual(ledger, [original, target])
            self.assertEqual((folder / result['document_sha256']).read_bytes(), data)
            self.assertNotEqual(result['resource_sha256'], result['document_sha256'])
            data = b'<html>missing file</html>'
            with self.assertRaisesRegex(ValueError, 'complete PDF'):
                acquire_original(*args, deadline=monotonic()+20, network=network)
            target = 'https://outside.example.com/anything.pdf'
            with self.assertRaisesRegex(ValueError, 'left its verified'):
                acquire_original(*args, deadline=monotonic()+20, network=network)
