"""Pin official source evidence and expose the unresolved V10-B parser gates."""
import base64
import gzip
import hashlib
import json
import os
import re
import unittest
from pathlib import Path
from urllib.parse import urljoin

from app.ingestion_acts import advance_acts
from collectors.protocols import Links,parse_html,request_for
from collectors.registry import validate_source

MANIFEST=Path(__file__).resolve().parents[2]/'docs/verification/page-validation-v10-b-source-manifest.json'
BOUNDARY={'start_pattern':r'^(?:EDITAL|PORTARIA) (?P<id>\d{1,4}/\d{4}) - (?P<issuer>[^\n]+)$',
          'ignore_pattern':r'^JORNAL OFICIAL$'}


def page(number,text,accepted=True):
    return {'page':number,'text':text,'validation':{'accepted':accepted}}


class OfficialCalendarEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.manifest=json.loads(MANIFEST.read_text())
        self.capture=self.manifest['captures']['calendar']
        self.body=gzip.decompress(base64.b64decode(self.capture['gzip_base64'],validate=True))
        self.source=validate_source(self.manifest['candidate_source'])

    def observed_urls(self):
        parser=Links()
        parser.feed(self.body.decode('utf-8'))
        literals=[]
        for _,_,attrs in parser.links:
            call=attrs.get('onclick','')
            match=re.fullmatch(r"AbreDiario\('([^'\\]+)'\);",call)
            if match:
                literals.append(urljoin(self.capture['url'],match[1]))
        return set(literals)

    def test_original_calendar_digest_and_post_representation_match(self):
        self.assertEqual(len(self.body),self.capture['bytes'])
        digest=hashlib.sha256(self.body).hexdigest()
        self.assertEqual(digest,self.capture['sha256'])
        self.assertEqual(digest,self.capture['json_post_sha256'])
        self.assertEqual(self.capture['status'],200)
        self.assertNotIn(b'__RequestVerificationToken',self.body)

    def test_observed_calendar_contains_exact_original_edition(self):
        urls=self.observed_urls()
        self.assertEqual(len(urls),self.manifest['calendar_evidence']['expected_editions'])
        self.assertIn(self.manifest['edition']['url'],urls)
        self.assertIn(self.manifest['calendar_evidence']['literal_call'].encode(),self.body)
        self.assertIn(self.manifest['calendar_evidence']['literal_function'].encode(),self.body)
        self.assertIn(self.manifest['calendar_evidence']['literal_behavior'].encode(),self.body)

    def test_existing_request_builder_matches_verified_json_post(self):
        url,body,headers=request_for(self.source,{})
        self.assertEqual(url,self.capture['url'])
        self.assertEqual(json.loads(body),self.capture['request_body'])
        self.assertEqual(headers['Content-Type'],'application/json')

    def test_manifest_does_not_claim_an_approved_production_reader(self):
        for key in ('counts_as_covered','source_cutover_allowed','reader_ready'):
            self.assertIs(self.manifest[key],False)
        self.assertIsNone(self.manifest['reader_revision'])
        self.assertFalse(self.source['enabled'])
        self.assertEqual(len(self.manifest['open_gates']),4)

    def test_calendar_uses_the_production_listing_transport_without_extra_fetches(self):
        from unittest.mock import patch
        from collectors.sources import _listing_page
        recipe=json.loads(MANIFEST.with_name('page-validation-v10-b1-reader.json').read_text())
        source=json.loads(json.dumps(self.manifest['candidate_source']))
        source['config']['record_reader']=recipe['record_reader']
        source=validate_source(source)
        with patch('collectors.sources.fetch',return_value=self.body) as fetch:
            requested,raw,records,metadata=_listing_page(source,{'start_date':'2025-09-01','end_date':'2025-09-30','page':1})
        self.assertEqual(fetch.call_count,1)
        self.assertEqual(requested,self.capture['url'])
        self.assertEqual(json.loads(fetch.call_args.kwargs['data']),self.capture['request_body'])
        self.assertEqual(raw,self.body)
        self.assertEqual({record['url'] for record in records},self.observed_urls())
        self.assertEqual(metadata['exhaustion'],'unknown')
        self.assertTrue(all(record['published_at'] for record in records))

    def test_month_partition_requires_a_dynamic_bounded_request(self):
        source=json.loads(json.dumps(self.manifest['candidate_source']))
        source['config']['date_partition']='month'
        with self.assertRaisesRegex(ValueError,'bind the current month and year'):
            validate_source(source)

    def test_official_month_is_fetched_once_and_advances_only_after_calendar_proof(self):
        from unittest.mock import patch
        from collectors.sources import collect
        from collectors.registry import register_targets
        import tempfile
        recipe=json.loads(MANIFEST.with_name('page-validation-v10-b2-reader.json').read_text())
        prior=MANIFEST.with_name(recipe['prior_recipe'])
        self.assertEqual(hashlib.sha256(prior.read_bytes()).hexdigest(),recipe['prior_recipe_sha256'])
        source=json.loads(json.dumps(self.manifest['candidate_source']))
        source['enabled']=True
        source['config']=recipe['config']
        source=validate_source(source)
        register_targets([source])
        cursor={'source':source['id'],'start_date':'2025-09-09','end_date':'2025-10-10','page':1}
        with tempfile.TemporaryDirectory() as directory,patch.dict(os.environ,{'DENTRO_SOURCE_ARCHIVE':directory,'DENTRO_DOWNLOAD_RESERVE_BYTES':'0'}), \
                patch('collectors.sources.fetch',return_value=self.body) as fetch:
            result=collect(source['id'],search_cursor=cursor,page_limit=1,document_limit=0,inventory_only=True)
        self.assertEqual(fetch.call_count,1)
        self.assertEqual(json.loads(fetch.call_args.kwargs['data']),recipe['templated_post_capture']['body'])
        self.assertIsNone(result['search_batch']['failure'],result)
        self.assertEqual(result['search_batch']['next_cursor']['publication_month'],'2025-10-01')
        self.assertEqual(result['search_batch']['pages'][0]['publisher_count'],22)
        self.assertEqual(len(result['search_batch']['pages'][0]['record_keys']),22)
        self.assertTrue(all('2025-09-09'<=item['published_at']<='2025-09-30' for item in result['observations']))
        self.assertEqual(len(result['observations']),16)
        self.assertEqual(result['search_batch']['pages'][0]['exhaustion'],'explicit_end')
        self.assertEqual(result['search_batch']['pages'][0]['calendar_evidence'],{'month':'2025-09-01','days':30,'publication_cells':22})
        self.assertFalse(result['search_batch']['listing_complete'])
        self.assertFalse(recipe['reader_ready'])

    def test_gate_calendar_reader_must_recover_each_literal_pdf_url(self):
        recipe=json.loads(MANIFEST.with_name('page-validation-v10-b1-reader.json').read_text())
        self.assertEqual(hashlib.sha256(MANIFEST.read_bytes()).hexdigest(),recipe['evidence_manifest_sha256'])
        source=json.loads(json.dumps(self.manifest['candidate_source']))
        source['config']['record_reader']=recipe['record_reader']
        records,metadata=parse_html(self.body,validate_source(source),self.capture['url'])
        self.assertEqual(len(records),self.manifest['calendar_evidence']['expected_editions'])
        self.assertEqual({record['url'] for record in records},self.observed_urls())
        self.assertEqual(len({record['record_key'] for record in records}),22)
        self.assertEqual({record['published_at'][:7] for record in records},{'2025-09'})
        edition=next(record for record in records if record['url']==self.manifest['edition']['url'])
        self.assertEqual(edition['published_at'],self.manifest['edition']['date'])
        self.assertEqual(edition['field_evidence']['url']['literal'],self.manifest['calendar_evidence']['literal_call'])
        self.assertEqual(metadata['exhaustion'],'unknown')
        self.assertFalse(recipe['reader_ready'])
        self.assertFalse(recipe['source_cutover_allowed'])


class ActOwnershipReleaseGateTest(unittest.TestCase):
    def test_audit_prefix_and_repeated_headers_are_excluded_with_a_complete_heading(self):
        pages=[page(1,'Auditoria administrativa sem concurso\nJORNAL OFICIAL\nEDITAL 01/2025 - Instituto A\nConcurso publico para provimento de cargos.'),
               page(2,'JORNAL OFICIAL\nRegras e remuneracao do concurso.')]
        result=advance_acts({'open':None},pages,BOUNDARY,at_end=True)
        confirmed=[act for act in result['acts'] if act['boundary_confirmed']]
        self.assertEqual(len(confirmed),1)
        act=confirmed[0]
        self.assertEqual(act['native_id'],'01/2025')
        self.assertNotIn('Auditoria',act['excerpt'])
        self.assertNotIn('JORNAL OFICIAL',act['excerpt'])

    def test_unreadable_page_cannot_confirm_a_cross_page_act(self):
        result=advance_acts({'open':None},[
            page(1,'EDITAL 01/2025 - Instituto A\nConcurso publico para cargos.'),
            page(2,'Untrusted continuation',False)],BOUNDARY,at_end=True)
        self.assertFalse(result['acts'][0]['boundary_confirmed'])
        self.assertEqual(result['acts'][0]['reason'],'unreadable_boundary')

    def test_gate_multiline_identity_must_survive_a_finite_page_boundary(self):
        boundary={**BOUNDARY,'heading_start_pattern':r'^(?:EDITAL|PORTARIA) '}
        first=advance_acts({'open':None},[page(21,'Auditoria de outro orgao\nEDITAL 01/')],boundary)
        result=advance_acts(first['cursor'],[page(22,'2025 - Instituto A\nConcurso publico para cargos de tecnologia.')],boundary,at_end=True)
        valid=[act for act in result['acts'] if act['boundary_confirmed']]
        self.assertEqual(len(valid),1)
        self.assertEqual(valid[0]['native_id'],'01/2025')
        self.assertNotIn('Auditoria',valid[0]['excerpt'])

    def test_gate_detached_annex_must_not_belong_to_an_intervening_act(self):
        result=advance_acts({'open':None},[
            page(1,'EDITAL 01/2025 - Instituto A\nConcurso publico para cargos.\nVer Anexo: Cronograma do Edital 01/2025'),
            page(2,'JORNAL OFICIAL\nPORTARIA 04/2025 - Orgao B\nProcesso administrativo sem relacao com o concurso.'),
            page(3,'JORNAL OFICIAL\nAnexo: Cronograma do Edital 01/2025\nInscricoes e datas de prova.')],BOUNDARY,at_end=True)
        self.assertEqual(len(result['acts']),3)
        annex=next(act for act in result['acts'] if act.get('is_annex'))
        self.assertFalse(annex['boundary_confirmed'])
        self.assertNotIn('annex_relationship',annex)
        unrelated=next(act for act in result['acts'] if act['native_id']=='04/2025')
        self.assertNotIn('Cronograma do Edital 01/2025',unrelated['excerpt'])

    def test_gate_annex_for_another_notice_must_remain_unowned(self):
        result=advance_acts({'open':None},[page(1,
            'EDITAL 01/2025 - Instituto A\nConcurso publico para cargos.\n'
            'Anexo: Cronograma do Edital 02/2025\nDatas pertencentes a outro edital.')],BOUNDARY,at_end=True)
        self.assertEqual(len(result['acts']),2)
        self.assertFalse(result['acts'][1]['boundary_confirmed'])
        self.assertEqual(result['acts'][0]['native_id'],'01/2025')
        self.assertNotIn('Cronograma do Edital 02/2025',result['acts'][0]['excerpt'])


@unittest.skipUnless(os.environ.get('DENTRO_V10B_EVIDENCE_DIR'),'Private original source captures not supplied')
class OriginalPublisherEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.root=Path(os.environ['DENTRO_V10B_EVIDENCE_DIR'])
        self.manifest=json.loads(MANIFEST.read_text())

    def test_authority_excerpts_are_bound_to_original_institution_and_portal_bytes(self):
        for name in ('institution','root'):
            capture=self.manifest['captures'][name]
            body=(self.root/capture['file']).read_bytes()
            self.assertEqual(hashlib.sha256(body).hexdigest(),capture['sha256'])
            self.assertEqual(len(body),capture['bytes'])
        for proof in self.manifest['authority_excerpts']:
            body=(self.root/self.manifest['captures'][proof['capture']]['file']).read_bytes()
            actual=body[proof['offset']:proof['offset']+proof['bytes']]
            self.assertEqual(actual,proof['literal'].encode())
            self.assertEqual(hashlib.sha256(actual).hexdigest(),proof['sha256'])

    def test_original_pdf_proves_detached_annex_destination_despite_intervening_publications(self):
        from pypdf import PdfReader
        raw=(self.root/'edition.pdf').read_bytes()
        self.assertEqual(len(raw),self.manifest['edition']['bytes'])
        self.assertEqual(hashlib.sha256(raw).hexdigest(),self.manifest['edition']['sha256'])
        reader=PdfReader(self.root/'edition.pdf')
        self.assertEqual(len(reader.pages),69)
        refs={(item.indirect_reference.idnum,item.indirect_reference.generation):number+1
              for number,item in enumerate(reader.pages)}
        links=[]
        for annotation in reader.pages[61].get('/Annots',[]):
            value=annotation.get_object()
            dest=value.get('/Dest')
            if dest is not None:
                links.append({'page':62,'target_page':refs[(dest[0].idnum,dest[0].generation)],
                    'rect':[float(x) for x in value['/Rect']],'destination':[str(x) for x in dest[1:]]})
        self.assertEqual(links,self.manifest['ownership_evidence']['annex']['pdf_internal_links'])
        self.assertEqual({link['target_page'] for link in links},{67})
        from app.pdf_internal_links import internal_links
        receipts=internal_links(str(self.root/'edition.pdf'),self.manifest['edition']['sha256'],[62])
        self.assertEqual(len(receipts),2)
        self.assertTrue(all(item['state']=='internal' and item['source_occurrences']==1 for item in receipts))
        self.assertEqual({item['target_page'] for item in receipts},{67})
        self.assertTrue(all(item['target_literal']==self.manifest['ownership_evidence']['annex']['target_literal'] for item in receipts))
        self.assertIn('CRONOGRAMA PREVISTO',' '.join(reader.pages[66].extract_text().split()))
        reference=' '.join(reader.pages[61].extract_text().split())
        label=' '.join(self.manifest['ownership_evidence']['annex']['reference_literal'].split())
        self.assertIn(label,reference)
        target=' '.join(reader.pages[66].extract_text().split())
        self.assertIn(self.manifest['ownership_evidence']['annex']['target_literal'],target)
        opening=reader.pages[21].extract_text()
        self.assertLess(opening.index('Processo'),opening.index('EDITAL'))


    def test_original_annex_is_a_separate_relationship_given_accepted_page_text(self):
        from app.pdf_internal_links import internal_links
        from app.pdf_text import _bounded_output
        from app.ingestion_annex_relationship import relate_annex
        recipe=json.loads(MANIFEST.with_name('page-validation-v10-b4-reader.json').read_text())
        candidate=json.loads(json.dumps(self.manifest['candidate_source']))
        candidate['config']['act_boundary']=recipe['act_boundary']
        validate_source(candidate)
        raw=_bounded_output(['pdftotext','-raw','-f','22','-l','69',str(self.root/'edition.pdf'),'-'])
        texts=raw.decode('utf-8').split('\f')
        self.assertEqual(texts.pop().strip(),'')
        self.assertEqual(len(texts),48)
        links=internal_links(str(self.root/'edition.pdf'),self.manifest['edition']['sha256'],[62])
        # Conditional parser evidence only: this does not create or replace any validation decision.
        pages=[page(number,text) for number,text in enumerate(texts,22)]
        next(item for item in pages if item['page']==62)['_pdf_internal_links']=links
        cursor,acts={'open':None},[]
        for start in range(0,len(pages),8):
            result=advance_acts(cursor,pages[start:start+8],recipe['act_boundary'],start+8>=len(pages))
            cursor=result['cursor']
            acts.extend(result['acts'])
        parent=next(act for act in acts if act.get('native_id')=='1/2025' and not act.get('is_annex'))
        annex=next(act for act in acts if act.get('is_annex') and act['start']['page']==67)
        related=relate_annex(annex,[parent],self.manifest['edition']['sha256'])
        self.assertTrue(related['boundary_confirmed'],related.get('reason'))
        self.assertEqual([parent['start']['page'],parent['end']['page']],[22,62])
        self.assertEqual(parent['reason'],'section_end')
        source_page=next(item for item in pages if item['page']==62)
        section_line=source_page['text'].splitlines().index('Secretaria-Geral da Presidência')+1
        self.assertLess(parent['end']['line'],section_line)
        self.assertEqual([related['start']['page'],related['end']['page']],[67,69])
        self.assertEqual(related['annex_relationship']['parent_unit_key'],parent['unit_key'])
        self.assertEqual(related['issuer'],self.manifest['ownership_evidence']['opening']['issuer_literal'])
        self.assertNotIn('Secretaria-Geral da Presidência',parent['excerpt'])
        self.assertFalse(recipe['reader_ready'])
