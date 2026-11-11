"""Verify direct PDF destinations and detached, separately bounded annex units."""
import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, FloatObject, NameObject, TextStringObject
from app.pdf_internal_links import internal_links
from app.ingestion_annex_relationship import relate_annex
from app.ingestion_acts import advance_acts
from test_ingestion_gazette import edition_pdf
from test_page_validation_official_recipe import BOUNDARY, page

LABEL = 'Anexos do Edital do Concurso Publico 01/2025'


def linked_pdf(target=1, rect=None, action=None, duplicate=False, destination=None, omit_dest=False):
    body = edition_pdf([['Ver Anexo: '+LABEL], ['Anexo: '+LABEL], ['Fim do anexo']])
    writer = PdfWriter()
    writer.clone_document_from_reader(PdfReader(io.BytesIO(body)))
    link = DictionaryObject({NameObject('/Subtype'):NameObject('/Link'),
        NameObject('/Rect'):ArrayObject([FloatObject(v) for v in (rect or [40,745,580,765])]),
        NameObject('/Dest'):ArrayObject([writer.pages[target].indirect_reference,NameObject('/XYZ'),*[FloatObject(v) for v in (destination or [40,760,0])]])})
    if omit_dest:
        link.pop(NameObject('/Dest'))
    if action:
        link[NameObject('/A')] = DictionaryObject({NameObject('/S'):NameObject(action)})
    writer.pages[0][NameObject('/Annots')] = ArrayObject([writer._add_object(link)] * (2 if duplicate else 1))
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


class PdfAnnexTest(unittest.TestCase):
    def read(self, body, digest=None):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'input.pdf'
            path.write_bytes(body)
            return internal_links(str(path), digest or hashlib.sha256(body).hexdigest(), [1])

    def test_direct_destination_binds_rectangle_and_both_literals_to_digest(self):
        body = linked_pdf()
        links = self.read(body)
        self.assertEqual(len(links),1)
        self.assertEqual(links[0]['state'],'internal')
        self.assertEqual(links[0]['target_page'],2)
        self.assertEqual(links[0]['literal'],'Ver Anexo: '+LABEL)
        self.assertEqual(links[0]['target_literal'],'Anexo: '+LABEL)
        self.assertEqual(links[0]['document_sha256'],hashlib.sha256(body).hexdigest())

    def test_supervised_packet_preserves_native_output_and_rejects_wrong_identity(self):
        from app.ingestion_gazette_link_cache import metadata_packet
        digest='a'*64
        packet={'kind':'pdf_internal_links','version':1,'digest':digest,'total_pages':2,'pages':{'1':[],'2':[]}}
        native=json.dumps({'total_pages':2})+'\n'
        pages,remainder=metadata_packet(json.dumps(packet)+'\n'+native,digest,1,2)
        self.assertEqual(pages,{1:[],2:[]})
        self.assertEqual(remainder,native)
        for change in [{'digest':'b'*64},{'version':True},{'pages':{'1':[]}},{'pages':{'01':[],'2':[]}}]:
            with self.subTest(change=change),self.assertRaises(ValueError):
                metadata_packet(json.dumps({**packet,**change})+'\n',digest,1,2)

    def test_changed_bytes_and_invalid_rectangles_are_not_proof(self):
        with self.assertRaisesRegex(ValueError,'digest'):
            self.read(linked_pdf(), '0'*64)
        for rect in [[-1,745,580,765],[40,745,700,765],[40,765,580,745]]:
            self.assertEqual(self.read(linked_pdf(rect=rect))[0]['state'],'invalid_rectangle')

    def test_destination_coordinates_and_external_actions_are_not_accepted(self):
        for point in [[40,900,0],[-1,760,0],[40,760,101]]:
            self.assertEqual(self.read(linked_pdf(destination=point))[0]['state'],'invalid_destination_coordinates')
        for action in ['/URI','/GoToR','/Launch']:
            self.assertEqual(self.read(linked_pdf(action=action,omit_dest=True))[0]['state'],'external_action')
        self.assertEqual(self.read(linked_pdf(action='/GoTo',omit_dest=True))[0]['state'],'unsupported_action')

    def test_named_destinations_and_unhandled_geometry_are_classified(self):
        for kind in ['named','rotation','crop']:
            writer=PdfWriter()
            writer.clone_document_from_reader(PdfReader(io.BytesIO(linked_pdf())))
            if kind=='named':
                writer.pages[0]['/Annots'][0].get_object()[NameObject('/Dest')]=TextStringObject('schedule')
            elif kind=='rotation':writer.pages[0][NameObject('/Rotate')]=FloatObject(90)
            else:writer.pages[0][NameObject('/CropBox')]=ArrayObject([FloatObject(value) for value in [0,0,500,792]])
            output=io.BytesIO()
            writer.write(output)
            expected='unsupported_destination' if kind=='named' else 'unsupported_geometry'
            with self.subTest(kind=kind):self.assertEqual(self.read(output.getvalue())[0]['state'],expected)

    def test_action_and_destination_is_explicitly_ambiguous(self):
        for action in ['/URI','/GoTo','/JavaScript']:
            self.assertEqual(self.read(linked_pdf(action=action))[0]['state'],'ambiguous_action')


class AnnexRelationshipTest(unittest.TestCase):
    def setUp(self):
        self.digest='a'*64
        self.parent=advance_acts({'open':None},[page(1,'EDITAL 01/2025 - Instituto A\nConcurso publico\nVer Anexo: '+LABEL)],BOUNDARY,True)['acts'][0]
        self.annex=advance_acts({'open':None},[page(3,'Anexo: '+LABEL+'\nCronograma'),page(4,'Fim do anexo')],BOUNDARY,True)['acts'][0]
        self.link={'state':'internal','document_sha256':self.digest,'source_page':1,'target_page':3,
                   'source_occurrences':1,'rect':[40,745,580,765],'destination':[40,760,0],
                   'literal':'Ver Anexo: '+LABEL,'target_literal':'Anexo: '+LABEL,'annotation':0}
        self.parent['pdf_links']={'1':[self.link]}

    def test_proven_layout_heading_keeps_independent_pdf_annex_identity(self):
        raw='## Anexo: '+LABEL+'\nCronograma'
        layout=page(3,raw)
        layout.update(_page_stage='layout',layout={'engine':'docling','blocks':[{'label':'section_header',
            'text':'Anexo: '+LABEL,'prov':[{'page_no':3}]}]})
        annex=advance_acts({},[layout,page(4,'Fim do anexo')],BOUNDARY,True)['acts'][0]
        result=relate_annex(annex,[self.parent],self.digest)
        self.assertTrue(result['boundary_confirmed'])
        self.assertEqual(result['annex_relationship']['parent_unit_key'],self.parent['unit_key'])
        self.assertEqual(layout['text'],raw)
        self.assertTrue(annex['excerpt'].startswith('## Anexo:'))

    def test_multi_page_annex_relates_to_original_parent_without_adjacency(self):
        result=relate_annex(self.annex,[self.parent],self.digest)
        self.assertTrue(result['boundary_confirmed'])
        self.assertEqual(result['annex_relationship']['parent_unit_key'],self.parent['unit_key'])
        self.assertNotEqual(result['unit_key'],self.parent['unit_key'])
        self.assertEqual([result['start']['page'],result['end']['page']],[3,4])
        self.assertEqual(result['issuer'],'Instituto A')

    def test_mismatched_notice_issuer_missing_link_and_revoked_parent_stay_unresolved(self):
        for change in ['notice','issuer','link','parent','target','digest']:
            parent,annex=copy.deepcopy(self.parent),copy.deepcopy(self.annex)
            if change=='notice':annex['annex_label']=annex['annex_label'].replace('01/2025','02/2025')
            if change=='issuer':annex['issuer']='Instituto B'
            if change=='link':parent.pop('pdf_links')
            if change=='parent':parent['boundary_confirmed']=False
            if change=='target':parent['pdf_links']['1'][0]['target_literal']='Anexo: Outro documento'
            if change=='digest':parent['pdf_links']['1'][0]['document_sha256']='b'*64
            with self.subTest(change=change):
                self.assertFalse(relate_annex(annex,[parent],self.digest)['boundary_confirmed'])

    def test_ambiguous_parents_or_duplicate_link_rectangles_are_rejected(self):
        self.assertFalse(relate_annex(self.annex,[self.parent,self.parent],self.digest)['boundary_confirmed'])
        self.parent['pdf_links']['1'].append(copy.deepcopy(self.link))
        self.assertFalse(relate_annex(self.annex,[self.parent],self.digest)['boundary_confirmed'])

    def test_repeated_reference_or_competing_destination_cannot_grant_ownership(self):
        self.parent['annex_references'][0]['page_occurrences']=2
        self.assertFalse(relate_annex(self.annex,[self.parent],self.digest)['boundary_confirmed'])
        self.parent['annex_references'][0]['page_occurrences']=1
        self.parent['pdf_links']['1'].append({**self.link,'destination':[40,700,0],'target_page':4})
        self.assertFalse(relate_annex(self.annex,[self.parent],self.digest)['boundary_confirmed'])

    def test_overlapping_unsupported_action_blocks_otherwise_valid_link(self):
        self.parent['pdf_links']['1'].append({**self.link,'state':'external_action'})
        self.assertFalse(relate_annex(self.annex,[self.parent],self.digest)['boundary_confirmed'])

    def test_split_reference_link_fragments_are_joined_only_for_one_destination(self):
        first={**self.link,'literal':'Anexos do Edital do Concurso Publico','rect':[100,745,580,765]}
        second={**self.link,'literal':'01/2025','rect':[40,730,90,745],'annotation':1}
        self.parent['pdf_links']['1']=[first,second]
        self.assertTrue(relate_annex(self.annex,[self.parent],self.digest)['boundary_confirmed'])
        second['destination']=[40,700,0]
        self.assertFalse(relate_annex(self.annex,[self.parent],self.digest)['boundary_confirmed'])
