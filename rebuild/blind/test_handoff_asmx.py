"""Verify exact bounded organizer inventory receipts at the public source boundary."""

from datetime import datetime, timezone
from io import BytesIO
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from rebuild.blind.handoff_asmx import _inventory, _profile, _root_binding, observe_first_page, verify_first_page
from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import canonical, digest


NAME = 'gestao-andamento-v1'
ROOT = 'https://www.gestaodeconcursos.com.br/'
FINAL = ROOT+'site/site/default.aspx'
EVENT = 'https://fundep.selecao.net.br/informacoes/71/'
TITLE = 'CONCURSO PÚBLICO DA EMATER-MG - EDITAL Nº 01/2026'
CASE = {'event':EVENT,'issuer':'emater','edition':'1/2026'}
POLICY = {'version':1,'scopes':[
    {'id':'gestao','url':ROOT,'kind':'organizer'},
    {'id':'fundep-event','url':EVENT,'kind':'organizer'}],
    'edges':[['gestao','fundep-event']]}
ROOT_BODY = f'''<script src="../js/scripts.js"></script>
<div id="box-andamento">
<article><h3>{TITLE}</h3><p><a href="{EVENT}">Saiba Mais</a></p></article>
<p id="btnVerMaisAndamento"><a href="#">Ver Mais</a></p>
<a id="eye-all-inscription-homologados" href="#list">Ver Todos</a></div>'''.encode()


def _row(code, url, title, issuer, *, edition='01/2026'):
    return {'Codigo':code,'Nomesite':title,'NomeFantasiaEntidade':issuer,'Nomeedital':edition,
            'Situacaosite':'A','Visivelsite':'S',
            'CamposMultiLinguagem':{'URL':{'ValorPortugues':url}}}


def _root(body=ROOT_BODY):
    return {'requested_url':ROOT,'url':FINAL,'hops':[{'url':ROOT,'status':302},{'url':FINAL,'status':200}],
            'content_type':'text/html','raw':body,'sha256':digest(body)}


class AsmxTests(unittest.TestCase):
    def setUp(self):
        self.profile = _profile(NAME,POLICY,**CASE)
        self.case = _row(1609,EVENT,TITLE,'EMATER – Empresa de Assistência Técnica e Extensão Rural')

    def inventory(self, *rows):
        payload = canonical({'d':canonical(list(rows)).decode()})
        return _inventory(self.profile,payload,normalized(TITLE),**CASE)

    def test_one_bounded_page_and_static_first_card_match(self):
        second = _row(1710,'https://fundep.selecao.net.br/informacoes/87/',
                      'Concurso Público - Secretaria de Fazenda','Secretaria de Fazenda')
        self.assertEqual(_root_binding(POLICY,self.profile,_root(),**CASE),normalized(TITLE))
        selected,count = self.inventory(self.case,second)
        self.assertEqual((selected['url'],selected['code'],count),(EVENT,1609,2))
        with self.assertRaisesRegex(ValueError,'exact first event'):
            self.inventory(second,self.case)

    def test_full_page_does_not_prove_terminal_coverage(self):
        other = [_row(code,'https://fundep.selecao.net.br/informacoes/'+str(code)+'/',
                      'Other official contest','Other public issuer') for code in range(1,10)]
        with self.assertRaisesRegex(ValueError,'terminal'):
            self.inventory(self.case,*other)
        with self.assertRaisesRegex(ValueError,'terminal'):
            self.inventory()

    def test_duplicate_code_url_and_same_issuer_edition_block_coverage(self):
        other_url = 'https://fundep.selecao.net.br/informacoes/74/'
        for candidate in (
            _row(1609,other_url,'Other official contest','Other issuer'),
            _row(1610,EVENT,'Other official contest','Other issuer'),
            _row(1610,other_url,'Disclosure of contest','EMATER',edition='001/2026'),
            _row(1610,other_url,'Disclosure of contest','EMATER',edition='01 / 2026'),
        ):
            with self.subTest(candidate=candidate),self.assertRaisesRegex(ValueError,'Duplicate event|same-edition sibling'):
                self.inventory(self.case,candidate)

    def test_ambiguous_matching_issuer_editions_cannot_establish_coverage(self):
        other_url = 'https://fundep.selecao.net.br/informacoes/74/'
        older = _row(1610,other_url,'Disclosure of contest','EMATER',edition='01 / 2025')
        self.assertEqual(self.inventory(self.case,older)[1],2)
        unclear = {**older,'Nomeedital':'Editais recentes'}
        with self.assertRaisesRegex(ValueError,'unambiguous edition'):
            self.inventory(self.case,unclear)

    def test_changed_root_or_missing_trust_never_sends_post(self):
        cases = (
            (_root(ROOT_BODY.replace(b'../js/scripts.js',b'../js/other.js')),POLICY,'exact reviewed application script'),
            (_root(ROOT_BODY.replace(b'id="box-andamento"',b'id="somewhere"')),POLICY,'section'),
            (_root(),{**POLICY,'edges':[]},'relationship'),
        )
        for root,policy,reason in cases:
            with self.subTest(reason=reason),patch('rebuild.blind.handoff_asmx.PublicHTTPS') as network:
                with self.assertRaisesRegex(ValueError,reason):
                    observe_first_page(NAME,policy,root,connection_factory=network,**CASE)
                network.assert_not_called()


class _Response(BytesIO):
    def __init__(self, raw, media, status=200):
        super().__init__(raw)
        self.status, self.media, self.length = status,media,len(raw)

    def getheader(self, name, default=None):
        return {'Content-Type':self.media,'Content-Length':str(len(self.getbuffer()))}.get(name,default)

    def read1(self, size=-1):
        result = super().read1(size)
        self.length -= len(result)
        return result


@unittest.skipUnless(os.environ.get('DENTRO_ASMX_CAPTURE'),'requires retained exact official ASMX receipts')
class RetainedAsmxTests(unittest.TestCase):
    def setUp(self):
        self.lab = Path(os.environ['DENTRO_ASMX_CAPTURE'])
        self.policy = json.loads((self.lab/'policy.json').read_bytes())
        self.receipts = [{**json.loads((self.lab/f'{name}.receipt.json').read_bytes()),
                          'raw':(self.lab/f'{name}.body').read_bytes()} for name in ('root','script','inventory')]

    def test_replays_actual_native_root_script_and_api_response_without_http(self):
        policy,receipts = self.policy,self.receipts
        proof = verify_first_page(NAME,policy,*receipts,**CASE)
        self.assertEqual(proof,json.loads((self.lab/'proof.json').read_bytes()))
        self.assertEqual((proof['observed_rows'],proof['terminal_page'],proof['event']['url']),(8,1,EVENT))
        changed = {**receipts[1],'raw':receipts[1]['raw']+b' '}
        changed['sha256'] = digest(changed['raw'])
        with self.assertRaisesRegex(ValueError,'script changed'):
            verify_first_page(NAME,policy,receipts[0],changed,receipts[2],**CASE)

    def test_only_exact_script_get_then_fixed_asmx_post_and_no_redirect_replay(self):
        root,script,inventory = self.receipts
        root = {**root,'retrieved_at':datetime.now(timezone.utc).isoformat()}
        for status in (200,302):
            first = _Response(script['raw'],script['content_type'],status)
            second = _Response(inventory['raw'],inventory['content_type'])
            with patch('rebuild.blind.handoff_asmx.PublicHTTPS') as network:
                connection = network.return_value
                connection.getresponse.side_effect = (first,second)
                if status==302:
                    with self.assertRaisesRegex(ValueError,'direct bounded'):
                        observe_first_page(NAME,self.policy,root,connection_factory=network,**CASE)
                    self.assertEqual(connection.request.call_count,1)
                    continue
                observation = observe_first_page(NAME,self.policy,root,connection_factory=network,**CASE)
                self.assertEqual(observation['proof']['observed_rows'],8)
                requests = connection.request.call_args_list
                self.assertEqual([item.args for item in requests],[
                    ('GET','/site/js/scripts.js'),('POST','/site/services/Concurso.asmx/GetConcursosEmAndamento')])
                self.assertEqual(requests[1].kwargs['body'],b'{"indice":0,"pagina":1,"tamanhoPagina":10}')
                self.assertNotIn('Cookie',requests[1].kwargs['headers'])


if __name__=='__main__':
    unittest.main()
