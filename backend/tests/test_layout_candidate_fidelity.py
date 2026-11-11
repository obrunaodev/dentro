"""Keep visible widget text and serializer escapes separate from numeric decisions."""
import hashlib
import io
from pathlib import Path
import tempfile
import unittest

from pypdf import PdfReader,PdfWriter
from pypdf.generic import ArrayObject,DictionaryObject,NameObject,FloatObject,DecodedStreamObject,TextStringObject
from app.pdf_signature_text import preserve_signature_text
from app.layout_literals import restore_cell_literals
from app.pdf_text import native_pdf_page
from app.document_quality import page_quality
from test_ingestion_gazette import edition_pdf


class SignatureAppearanceTest(unittest.TestCase):
    def pdf(self,directory,kind='/Sig',large=False,rotation=False):
        writer=PdfWriter()
        writer.clone_document_from_reader(PdfReader(io.BytesIO(edition_pdf([
            ['Documento oficial com texto suficiente sobre os requisitos do cargo.'],['Outra pagina com texto independente.']]))))
        physical=writer.pages[0]
        appearance=DecodedStreamObject()
        appearance.set_data(b'BT /F1 10 Tf 0 10 Td (Assinatura 90/2024 codigo 7788) Tj ET')
        appearance[NameObject('/Type')]=NameObject('/XObject')
        appearance[NameObject('/Subtype')]=NameObject('/Form')
        appearance[NameObject('/BBox')]=ArrayObject([FloatObject(n) for n in [0,0,540,30]])
        appearance[NameObject('/Resources')]=physical['/Resources']
        widget=DictionaryObject({NameObject('/Subtype'):NameObject('/Widget'),NameObject('/FT'):NameObject(kind),
            NameObject('/T'):TextStringObject('signature'),NameObject('/F'):FloatObject(4),
            NameObject('/Rect'):ArrayObject([FloatObject(n) for n in ([0,0,612,792] if large else [40,20,580,50])]),
            NameObject('/AP'):DictionaryObject({NameObject('/N'):writer._add_object(appearance)})})
        physical[NameObject('/Annots')]=ArrayObject([writer._add_object(widget)])
        if rotation:physical[NameObject('/Rotate')]=FloatObject(90)
        path=Path(directory)/'input.pdf'
        with path.open('wb') as output:writer.write(output)
        return str(path)

    def test_visible_signature_text_is_preserved_and_still_requires_numeric_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            path=self.pdf(directory)
            page={'page':1,'text':'Documento oficial com texto suficiente sobre os requisitos do cargo.'}
            fixed=preserve_signature_text(path,[page])[0]
            self.assertIn('90/2024',fixed['text'])
            self.assertIn('7788',fixed['text'])
            self.assertNotIn('validation',fixed)
            self.assertNotIn('7788',page['text'])
            self.assertEqual(fixed,preserve_signature_text(path,[fixed])[0])
            proof=fixed['signature_appearance_evidence'][0]
            self.assertEqual(proof['digest'],hashlib.sha256(Path(path).read_bytes()).hexdigest())
            original=native_pdf_page(path,1)
            self.assertTrue(page_quality(fixed,'layout',original)['accepted'])
            self.assertFalse(page_quality({**fixed,'text':fixed['text'].replace('7788','7789')},'layout',original)['accepted'])
            other={'page':2,'text':'Outra pagina com texto independente.'}
            self.assertEqual(preserve_signature_text(path,[other]),[other])

    def test_unsupported_widgets_and_large_appearances_do_not_copy_body_content(self):
        with tempfile.TemporaryDirectory() as directory:
            page={'page':1,'text':'Conteudo original.'}
            for options in [{'kind':'/Tx'},{'large':True}]:
                with self.subTest(options=options):self.assertEqual(preserve_signature_text(self.pdf(directory,**options),[page]),[page])
            rotated=preserve_signature_text(self.pdf(directory,rotation=True),[page])[0]
            self.assertEqual(rotated['text'],page['text'])
            self.assertEqual(rotated['signature_appearance_issue'],'unsupported_geometry')


class LayoutCellLiteralTest(unittest.TestCase):
    def page(self,text,cells,page=1):
        return {'page':1,'text':text,'layout':{'tables':[{'prov':[{'page_no':page}],
            'data':{'table_cells':[{'text':cell} for cell in cells]}}]}}

    def test_generated_pipe_escape_is_restored_only_in_evidenced_table_rows(self):
        page=self.page('| A&#124;B | valor |\nOutside A&#124;B',['A|B','valor'])
        fixed=restore_cell_literals(page)
        self.assertEqual(fixed['text'],'| A|B | valor |\nOutside A&#124;B')
        self.assertIn('&#124;',page['text'])
        self.assertIn('layout_literal_evidence',fixed)
        self.assertEqual(restore_cell_literals(self.page('| A&#124;B |',['A|B'],2))['text'],'| A&#124;B |')

    def test_literal_html_and_ambiguous_cells_are_not_decoded(self):
        page=self.page('| &#124; |',['&#124;'])
        self.assertEqual(restore_cell_literals(page),page)
        ambiguous=self.page('| &#124; | &#124; |',['|','&#124;'])
        fixed=restore_cell_literals(ambiguous)
        self.assertEqual(fixed['text'],ambiguous['text'])
        self.assertEqual(fixed['layout_literal_issue'],'ambiguous_generated_escape')
