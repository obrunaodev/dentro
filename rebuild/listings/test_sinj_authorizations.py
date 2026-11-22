"""Prove an authorization stays within its own printed column and heading."""
from unittest import TestCase

from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.listings.sinj_authorizations import collect


class AuthorizationTests(TestCase):
    def test_accepts_an_exact_portaria_without_borrowing_across_columns(self):
        head = 'PÁGINA 3' + ' '*145 + 'DIÁRIO'
        act = ['PORTARIA Nº 38, DE 10 DE MARÇO DE 2025',
               'O SECRETÁRIO DE ESTADO DE ADMINISTRAÇÃO DO DISTRITO, no uso das atribuições,',
               'resolve:',
               'Art. 1º Autorizar a realização de concurso público para o provimento de',
               'empregos públicos do quadro permanente da Companhia Pública (CP), nas carreiras.']
        proof = {'date':'2025-03-11','edition_url':'https://journal.example.gov.br/edition.pdf',
                 'edition_sha256':'a'*64}
        scope = dict(level='state',power='executive',jurisdiction_uf='53',jurisdiction_city=None)
        page = '\n'.join([head,*[('COMPRA DE MATERIAIS').ljust(85)+line for line in act]])
        record, = collect(proof,[page],scope)
        validate_evidence(record)
        self.assertEqual(record['identity']['identifier'],'38/2025')
        self.assertEqual(record['beneficiary']['name'],'Companhia Pública')
        self.assertEqual(record['lifecycle'],'authorized')
        mixed = '\n'.join([head,*[line.rjust(len(line)+85) for line in act[:3]],*act[3:]])
        self.assertEqual(list(collect(proof,[mixed],scope)),[])
        unrelated = '\n'.join([head,*[' '*85+line for line in
            [*act[:3],'EDITAL Nº 9',*act[3:]]]])
        self.assertEqual(list(collect(proof,[unrelated],scope)),[])
