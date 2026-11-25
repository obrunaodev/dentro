"""Check DOEMPI exact issuer, date and pagination boundaries."""

from datetime import date
import json
from unittest import TestCase

from rebuild.listings.range_doempi import ROOT, issuer_candidates, listed
from rebuild.listings.range_http import Response


class DoempiTests(TestCase):
    def test_deduplicates_same_edition_and_rejects_foreign_cursor(self):
        issuer = {'id':8,'label':'prefeitura municipal de exemplo'}
        url = ROOT+'/visualizar/diario/91'
        row = {'date':'25/11/2026','entity_name':issuer['label'],'edition_url':url,'edition_label':'4'}
        props = {'prefecture':{'id':8,'name':issuer['label']},'filters':{'entity_id':8},
                 'prefectures':[{'id':8,'name':issuer['label'],'entity_type':1}],
                 'entries':{'current_page':1,'data':[row,row],'next_page_url':None}}

        def response():
            state = {'component':'Frontend/OfficialDiary/Index','props':props}
            raw = ('<script data-page="app" type="application/json">'+json.dumps(state)+'</script>').encode()
            return Response(ROOT+'?entity_id=8',raw,200,{})

        self.assertEqual(issuer_candidates(response()),{(issuer['label'],1):8})
        self.assertEqual(listed(response(),date(2026,11,25),issuer,1),({url:'4'},None))
        props['entries']['next_page_url']=ROOT+'?entity_id=9&page=2'
        with self.assertRaisesRegex(ValueError,'continuation'):
            listed(response(),date(2026,11,25),issuer,1)
