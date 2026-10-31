import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape
from xml.etree import ElementTree as ET

from backend.collectors.protocols import workbook_rows,parse_spreadsheet
from backend.collectors.sources import collect
from tests.collector_config import register_source


def workbook(rows,sheet='Publications',external=False):
    output=io.BytesIO()
    with zipfile.ZipFile(output,'w') as archive:
        archive.writestr('xl/workbook.xml',f'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="{sheet}" r:id="r1"/></sheets></workbook>')
        archive.writestr('xl/_rels/workbook.xml.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Target="worksheets/sheet1.xml"'+(' TargetMode="External"' if external else '')+'/></Relationships>')
        xml=[]
        for number,cells in enumerate(rows,1):
            xml.append(f'<row r="{number}">'+''.join(f'<c r="{chr(65+i)}{number}" t="inlineStr"><is><t>{escape(str(value))}</t></is></c>' for i,value in enumerate(cells))+'</row>')
        archive.writestr('xl/worksheets/sheet1.xml','<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'+''.join(xml)+'</sheetData></worksheet>')
    return output.getvalue()


class SpreadsheetSourceTest(unittest.TestCase):
    def setUp(self):
        self.source=register_source('https://publisher.org.br/authorizations.xlsx',adapter='spreadsheet',role='authorization',
            config={'sheet':'Publications','fields':{'title':'Act','url':'Link','published_at':'Published','institution':'Issuer','excerpt':'Description'},'filters':{'Type':['Concurso público']}})
        self.rows=[['Act','Link','Published','Issuer','Description','Type'],
            ['Portaria 123/2026','https://publisher.org.br/acts/123','2026-06-22','Observed issuer','Cargos a confirmar','Concurso público'],
            ['Portaria 124/2026','https://publisher.org.br/acts/124','2026-07-01','Other issuer','Existing appointment','Provimento'],
            ['Portaria 125/2026','https://publisher.org.br/acts/125','2026-08-01','Other issuer','Temporary','Temporário']]

    def test_only_user_selected_row_types_are_collected(self):
        rows,_=parse_spreadsheet(workbook(self.rows),self.source,self.source['url'])
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['title'],'Portaria 123/2026')
        self.assertEqual(rows[0]['published_at'],'2026-06-22')

    def test_workbook_and_literal_row_location_are_retained(self):
        rows,_=parse_spreadsheet(workbook(self.rows),self.source,self.source['url'])
        self.assertEqual(rows[0]['sheet'],'Publications')
        self.assertEqual(rows[0]['row'],'2')
        self.assertEqual(rows[0]['workbook_url'],self.source['url'])

    def test_no_institution_identity_is_inferred_from_source_label(self):
        rows,_=parse_spreadsheet(workbook(self.rows),self.source,self.source['url'])
        self.assertEqual(rows[0]['institution'],'Observed issuer')

    def test_missing_sheet_is_explicit(self):
        with self.assertRaises(ValueError):
            parse_spreadsheet(workbook(self.rows,sheet='Different'),self.source,self.source['url'])

    def test_external_worksheet_relationship_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_spreadsheet(workbook(self.rows,external=True),self.source,self.source['url'])

    def test_malformed_archives_are_rejected(self):
        with self.assertRaises(ValueError):
            parse_spreadsheet(b'not a workbook',self.source,self.source['url'])

    def test_missing_required_fields_do_not_become_fake_publications(self):
        body=workbook([self.rows[0],['','https://publisher.org.br/acts/123','','Issuer','','Concurso público']])
        with self.assertRaises(ValueError):
            parse_spreadsheet(body,self.source,self.source['url'])

    def test_external_or_private_article_links_are_rejected(self):
        for url in ('https://other.org.br/acts/123','https://127.0.0.1/private','http://publisher.org.br/123'):
            with self.subTest(url=url),self.assertRaises(ValueError):
                parse_spreadsheet(workbook([self.rows[0],['Act',url,'2026-06-22','Issuer','','Concurso público']]),self.source,self.source['url'])

    def test_no_date_is_invented_when_column_is_empty(self):
        self.rows[1][2]=''
        rows,_=parse_spreadsheet(workbook(self.rows),self.source,self.source['url'])
        self.assertEqual(rows[0]['published_at'],'')

    def test_real_multi_sheet_fixture_requires_explicit_sheet(self):
        body=(Path(__file__).parent/'fixtures/collectors/mgi_2026.xlsx').read_bytes()
        with self.assertRaises(ValueError):
            workbook_rows(body)
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            root=ET.fromstring(archive.read('xl/workbook.xml'))
            sheet=next(node.attrib['name'] for node in root.iter() if node.tag.endswith('}sheet') and node.attrib['name'].startswith('Autorizações Detalhadas'))
        name,rows=workbook_rows(body,sheet)
        self.assertEqual(name,sheet)
        self.assertGreater(len(rows),5)

    def test_collection_archives_workbook_before_following_observed_acts(self):
        body=workbook(self.rows)
        with tempfile.TemporaryDirectory() as directory,patch.dict(os.environ,{'DENTRO_SOURCE_ARCHIVE':directory}),patch('backend.collectors.sources.fetch',return_value=body),patch('backend.collectors.documents.fetch',return_value=b'<article>Autoriza concurso publico</article>'):
            result=collect(self.source['id'])
            self.assertEqual((Path(directory)/result['archive_key']).read_bytes(),body)
        self.assertEqual(result['status'],'partial')
        self.assertEqual(result['observations'][0]['documents'][0]['url'],'https://publisher.org.br/acts/123')
