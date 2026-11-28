from datetime import date
from functools import partial
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase

from rebuild.listings import date_range, dioe_archive, municipal_archive_referrals, reader_act_evidence
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from rebuild.transport.bodies import retain
from rebuild.listings.test_municipal_archive_referrals import pdf

SCOPE = 'municipal:executive:35:3500204'
CITY = 'Adolfo'
ISSUER = 'Prefeitura Municipal de ' + CITY
PORTAL = 'https://www.adolfo.sp.gov.br/'
ROOT = 'https://imprensaoficialmunicipal.com.br/adolfo'
DAY = date(2026, 11, 18)
INDEX = 'https://dosp.com.br/api/index.php/dioedata.js/123/2026-11-18/2026-11-18?callback=dioe'
URL = 'https://dosp.com.br/diario/sp/adolfo/2026-11-18/ed-17a-123456-abcdef012345.pdf'
ROW = dict(data=str(DAY), iddo=123456, edicao_do='17A', pgtotal=1, link=URL)
JOURNAL = dict(scope=SCOPE, title='diario oficial - adolfo', archive=ROOT, issuer_portal=PORTAL, dioe_client='123')
LANDING = b"""<h1>Diario Oficial - Adolfo</h1><input id="from"><input id="to"><input id="filtrodata">
<form id="busca-ia" data-cid="123"></form><script>
var urlapi = 'dioedata'
$.ajax({url: 'https://dosp.com.br/api/index.php/'+urlapi+'.js/123/'+datai+'/'+dataf+'?callback=dioe'})
</script>"""
COVER = ['Diario Oficial - Adolfo', '18/11/2026 Ano I | Edicao n. 17A',
         'Publicacao Oficial do Municipio de Adolfo, conforme Lei Municipal']
OPENING = [ISSUER.upper(), 'EDITAL DE ABERTURA DE INSCRICOES', 'CONCURSO PUBLICO N. 004/2026',
           ISSUER + ' faz saber que estarao abertas as inscricoes para Concurso Publico,',
           'para provimento dos cargos constantes no Anexo I.', 'O regime juridico sera o celetista.',
           'Adolfo, 17 de novembro de 2026.', 'Maria da Silva', 'Prefeita Municipal', ISSUER.upper()]


def index(rows):
    return Response(INDEX, ('dioe(' + json.dumps({'data': rows}) + ');').encode(), 200, {})


class DioeTests(TestCase):
    def test_government_delegation_to_dated_index_to_signed_opening_replays_offline(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            portal = dict(root=PORTAL, authority=ISSUER,
                          root_sha256=retain(folder, f'<a href="{ROOT}">Diario Oficial</a>'.encode()))
            landing = Response(ROOT, LANDING, 200, {'content-type': 'text/html'})
            documents = {ROOT: landing, INDEX: index([ROW]), URL: Response(URL, pdf(COVER + OPENING), 200, {})}
            routes, issues = municipal_archive_referrals.qualify(
                SCOPE, portal, DAY, folder, monotonic()+20, lambda url, deadline: documents[url], [])
            self.assertEqual(issues, [])
            proof = routes[0][3]
            self.assertEqual(proof['daily_reader']['edition_journal'], JOURNAL)
            root = dict(scope=SCOPE, kind='publication_directory', branch='executive', id='municipal-example')
            profile = dict(edition_scope=SCOPE, edition_issuer=ISSUER.lower(), edition_journal=JOURNAL, adapter='portal',
                           protocol='scoped-edition-daily', hosts=['imprensaoficialmunicipal.com.br','dosp.com.br'])
            target = dict(root=root, url=ROOT, profile=profile, publisher_evidence=proof)
            def network(url, *args, **kwargs):
                return documents[url]
            result = date_range.observe((root,ROOT,profile,DAY),(DAY,DAY),folder,{},monotonic()+20,
                                        fetch_class=partial(OfficialFetch,network=network))
            self.assertEqual(result['state'], 'checked')
            lead, = result['publications']
            act = reader_act_evidence.replay(result, lead, folder, target)
            self.assertEqual(act['identity']['identifier'], '4/2026')
            result['requests'][-1]['parent'] = ROOT
            with self.assertRaisesRegex(ValueError,'originate'):
                reader_act_evidence.replay(result, lead, folder, target)

    def test_false_tenant_date_number_page_count_and_non_original_are_rejected(self):
        for key, value in [('data','2026-11-17'),('edicao_do','7'),('iddo',123),('pgtotal',False),
                           ('link',URL.replace('/adolfo/', '/adolfo-do-sul/')),('link',URL+'?redirect=other')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                dioe_archive.members(index([dict(ROW, **{key:value})]), JOURNAL, DAY)
        with self.assertRaises(ValueError):
            dioe_archive.members(index([ROW,ROW]), JOURNAL, DAY)
        self.assertEqual(dioe_archive.members(index({'error': {'code':400,'message':'Bad Request: Nenhum resultado encontrado.'}}),
                                              JOURNAL, DAY), {})
        for old, new in [('Adolfo, conforme','Adolfo do Sul, conforme'),('17A','17B'),('18/11','17/11')]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                dioe_archive.verify_pdf(['\n'.join(COVER).replace(old,new)],JOURNAL,DAY,('17A',1))
        with self.assertRaisesRegex(ValueError,'page_count'):
            dioe_archive.verify_pdf(['\n'.join(COVER)],JOURNAL,DAY,('17A',2))

    def test_live_controls_and_city_heading_must_bind_one_scoped_client(self):
        for old, new in [(b'Adolfo',b'Outro'), (b'/123/',b'/321/'), (b'dioedata',b'filtrasecao')]:
            with self.subTest(old=old), self.assertRaisesRegex(ValueError, 'filter_changed'):
                dioe_archive.journal(Response(ROOT,LANDING.replace(old,new),200,{}),SCOPE,'adolfo',PORTAL)

    def test_sibling_directory_needs_the_executives_own_colophon_block(self):
        from rebuild.listings.dioe_sibling import colophon
        cover = '\n'.join(['SUMARIO          EXPEDIENTE', 'Poder Executivo        ENTIDADES',
                          ISSUER, 'CNPJ 01.234.567/0001-89', 'Site: www.adolfo.sp.gov.br',
                          'Diario: www.imprensaoficialmunicipal.com.br/adolfo', 'Camara Municipal de Adolfo'])
        self.assertTrue(colophon(cover,JOURNAL,ISSUER.lower()))
        for old,new in [(ISSUER,ISSUER+' do Sul'), ('Site: www.adolfo','Site: www.outro'),
                        ('Diario:', 'Camara Municipal de Adolfo\nDiario:'), ('/adolfo','/outra')]:
            with self.subTest(old=old):
                self.assertFalse(colophon(cover.replace(old,new),JOURNAL,ISSUER.lower()))

    def test_tenant_delegation_on_portal_not_found_page_is_rejected(self):
        from rebuild.listings.source_discovery_worker import _verified_portal
        url = PORTAL + '?pagina=404'
        with TemporaryDirectory() as tmp, self.assertRaisesRegex(ValueError,'portal_not_found'):
            _verified_portal(dict(url=url,authority=ISSUER),Path(tmp),monotonic()+5,
                             lambda u,d: Response(u,b'<title>Prefeitura Municipal de Adolfo</title>',200,{}))

    def test_sibling_referrals_preserve_the_tenant_across_www_and_trailing_slash(self):
        from rebuild.listings.dioe_sibling import _journal_from_peer
        def unavailable(url, deadline):
            self.assertEqual(url, ROOT)
            raise OSError('fixture tenant offline')
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            raw = f'<a href="{ROOT}">Diario oficial do municipio</a>'.encode()
            proof = dict(root='https://adolfo.sp.leg.br/', root_charset='utf-8', root_sha256=retain(folder,raw))
            with self.assertRaisesRegex(OSError,'fixture tenant offline'):
                _journal_from_peer(SCOPE,proof,DAY,folder,0,unavailable,ROOT.replace('://','://www.')+'/')
            with self.assertRaisesRegex(ValueError,'referral_missing'):
                _journal_from_peer(SCOPE,proof,DAY,folder,0,unavailable,ROOT+'-do-sul')
