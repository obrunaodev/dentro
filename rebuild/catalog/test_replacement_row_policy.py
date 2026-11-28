"""Check the literal identity and scope controls for a paired replacement."""

from copy import deepcopy
from unittest import TestCase

from rebuild.extraction.queue import StaleWork
from rebuild.catalog.handoff_amendment_source import _edge
from rebuild.catalog.replacement_row_policy import _identity, _structure, _values, native_row


_OPENING = {'number':'63/2025','act_date':'2025-05-02'}
_CLAUSE = '2.1. Os empregos públicos constam do Quadro II deste edital.'


class CurrentHandoffEvidenceTests(TestCase):
    def test_missing_or_ambiguous_exact_edge_is_a_stale_proof(self):
        receipt = {'url':'https://source.gov.br/contest','sha256':'a'*64}
        target = {'url':'https://source.gov.br/amendment.pdf','date':'2025-08-02',
                  'kind':'document','parent':receipt['url']}
        edge = {key:target[key] for key in ('url','date','kind')}
        edge.update(parent_url=receipt['url'],parent_sha256=receipt['sha256'])
        self.assertEqual(_edge({'edges':[edge],'receipt':receipt},{'task':target}),edge)
        for edges in ([],[edge,edge]):
            with self.subTest(edges=edges),self.assertRaises(StaleWork):
                _edge({'edges':edges,'receipt':receipt},{'task':target})


def _part(page, y, text):
    return {'page':page,'box':[30,y,580,y+15],'text':text}


def _amendment():
    return {'heading':_part(1,20,'SEGUNDA RETIFICAÇÃO DO EDITAL DO CONCURSO PÚBLICO ORG-X Nº 63/2025'),
            'previous_marker':_part(1,100,'Onde se lê: '+_CLAUSE),
            'previous_header':_part(2,20,''),'previous_row':_part(2,50,''),
            'replacement_marker':_part(3,100,'leia-se: '+_CLAUSE),
            'continuation_header':_part(4,20,'Vagas Jornada Local da Vaga Remuneração Emprego Público Requisitos AC PCD PPP'),
            'replacement_header':_part(4,40,''),'replacement_row':_part(4,75,''),
            'signature':_part(6,20,'Serra Azul (MG), 02 de agosto de 2025.'),
            'seal':_part(6,100,'Referência: Processo nº 0000.00.0000000/2025-99 SEI nº 123456789')}


def _row_example():
    def words(text, coordinates, y):
        return [{'text':term,'bbox':[x,y,x+12,y+8]} for term,x in zip(text.split(),coordinates,strict=True)]

    headings = 'Emprego Público Requisito AC PCD PPP Jornada Local da Vaga Remuneração'
    heading = _part(4,50,headings)
    row = _part(4,80,'')
    heading['lines'] = [words(headings,(45,85,170,253,285,320,360,412,435,446,489),52)]
    row['lines'] = [words('Técnico Ambiental Limites 4 2 - 30 h/s Serra Azul R$ 5.259,72',
                          (45,85,162,255,286,324,365,376,413,438,493,505),82)]
    return heading,row


class ReplacementPolicyTests(TestCase):
    def test_individual_act_and_city_signed_date_are_parsed(self):
        parts = _amendment()
        self.assertEqual(_identity(parts,_OPENING,'ORG-X','2025-08-04'),
                         {'ordinal':'segunda','signed_on':'2025-08-02','sei_document':'123456789',
                          'process':'0000.00.0000000/2025-99'})
        parts['seal']['text'] = parts['seal']['text'].split(' SEI')[0]
        with self.assertRaisesRegex(ValueError,'individual SEI document'):
            _identity(parts,_OPENING,'ORG-X','2025-08-04')

    def test_common_process_does_not_make_a_sibling_amendment_the_same_act(self):
        original = _amendment()
        sibling = deepcopy(original)
        sibling['seal']['text'] = sibling['seal']['text'].replace('123456789','123456788')
        first,second = (_identity(parts,_OPENING,'ORG-X','2025-08-04') for parts in (original,sibling))
        self.assertEqual(first['process'],second['process'])
        self.assertNotEqual(first,second)

    def test_previous_row_or_skipped_continuation_cannot_be_operative(self):
        parts = _amendment()
        _structure(parts)
        for key,page in (('replacement_row',2),('continuation_header',3),('replacement_marker',2)):
            changed = deepcopy(parts)
            changed[key]['page'] = page
            with self.subTest(key=key),self.assertRaises(ValueError):
                _structure(changed)

    def test_aligned_native_columns_derive_exact_role_values(self):
        header,row = _row_example()
        result = native_row(header,row)
        self.assertEqual(result,{'title':'Técnico Ambiental','workplace':'Serra Azul','weekly_hours':30,
                                'salary_brl_cents':525972,'vacancies':{'total':6,'open':4,'pcd':2,'ppp':0}})
        row['lines'][0][4]['bbox'][0] = 270
        with self.assertRaisesRegex(ValueError,'align'):
            native_row(header,row)

    def test_unreadable_count_and_zero_vacancies_are_withheld(self):
        for value in ('? 2 - 30 h/s Serra Azul R$ 5.259,72','- - - 30 h/s Serra Azul R$ 5.259,72'):
            with self.subTest(input=value),self.assertRaises(ValueError):
                _values('Técnico Ambiental',value)
