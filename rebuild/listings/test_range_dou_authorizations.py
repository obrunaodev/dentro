"""Exercise the official listing-to-original-article authorization route."""

from copy import deepcopy
from datetime import date
from html import escape
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from urllib.parse import parse_qs, urlsplit

from rebuild.core.encoding import digest
from rebuild.listings.date_range import observe
from rebuild.listings.range_dou_authorizations import _employer, replay_authorization, replay_unallocated_authorization
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response


DAY = date(2026, 7, 3)
ROOT = 'https://www.in.gov.br/leiturajornal'
PROFILE = {'adapter': 'dou', 'hosts': ['www.in.gov.br']}
THE_ROOT = {'id': 'federal-dou', 'kind': 'publication_directory', 'scope': 'test', 'branch': 'publisher'}
TITLE = 'PORTARIA MGI Nº 5.508, DE 3 DE JULHO DE 2026'
ISSUER = 'Ministério da Gestão e da Inovação em Serviços Públicos/Gabinete da Ministra'
EMPLOYER = 'Banco Central do Brasil'
EXCERPT = 'Autoriza a realização de concurso público para provimento de cargos.'
CLAUSE = 'Fica autorizada a realização de concurso público para provimento de cargos no quadro de pessoal do ' + EMPLOYER + '.'
SLUG = 'portaria-mgi-5.508-716755304'
ARTICLE = 'https://www.in.gov.br/web/dou/-/' + SLUG
ROUTES = '''<script>return "/leiturajornal?data=" + date + "&secao=" + section;</script>
<script>const url = "/o/tagsRest/tags/getTags?date=" + date;</script>
<script>var new_url = "/web/dou/-/" + urlTitle;</script>
<span id="badge-do1e" data-section="do1e"></span>'''


def article(clause=CLAUSE, *, link_page='11', issuer=ISSUER):
    link = 'http://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=03/07/2026&jornal=613&pagina=' + link_page
    return f'''<a id="versao-certificada" href="{escape(link)}">PDF</a>
<article id="materia">
  <div class="detalhes-dou">Publicado em: 03/07/2026 | Edição: 123-F | Seção: 1 - Extra F | Página: 11 Órgão: {issuer}</div>
  <div class="texto-dou"><p class="identifica">{TITLE}</p>
    <p>{EXCERPT}</p>
    <p>Art. 1º {clause}</p>
    <p>Art. 2º Esta Portaria entra em vigor na data de sua publicação.</p>
  </div>
  <div class="informacao-conteudo-dou">Este conteúdo não substitui o publicado na versão certificada.</div>
</article>'''.encode()


class AuthorizationAcquisitionTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.bodies = Path(directory.name)
        self.row = {'urlTitle': SLUG, 'title': TITLE, 'pubDate': '03/07/2026', 'pubName': 'DO1_EXTRA_F',
                    'editionNumber': '123-F', 'numberPage': '11', 'hierarchyStr': ISSUER, 'content': EXCERPT}
        self.flags = {'DO1E': True}

    def scan(self, body, extra_articles=()):
        articles = {self.row['urlTitle']: body, **{row['urlTitle']: raw for row, raw in extra_articles}}
        def network(url, method, _body, _headers, _limit, _deadline):
            self.assertEqual(method, 'GET')
            parsed = urlsplit(url)
            params = parse_qs(parsed.query)
            if url == ROOT:
                payload = {}
            elif parsed.path.endswith('/getTags'):
                return Response(url, json.dumps({'serializable': {'jsonObject': self.flags}}).encode(),
                                200, {'content-type': 'application/json'})
            elif parsed.path.startswith('/web/dou/-/'):
                return Response(url, articles[parsed.path.rsplit('/', 1)[-1]],
                                200, {'content-type': 'text/html; charset=UTF-8'})
            else:
                section = params['secao'][0].upper()
                extra = section == 'DO1E'
                payload = {'dateUrl': '03-07-2026', 'section': 'DO1E,DO1_EXTRA_F' if extra else section,
                           'typeNormDay': self.flags,
                           'jsonArray': [self.row, *(row for row, _ in extra_articles)] if extra else []}
            raw = ROUTES + '<script id="params" type="application/json">' + json.dumps(payload) + '</script>'
            return Response(url, raw.encode(), 200, {'content-type': 'text/html'})

        def fetch_class(root, profile, directory, deadline, **options):
            return OfficialFetch(root, profile, directory, deadline, network=network, **options)

        return observe((THE_ROOT, ROOT, PROFILE, DAY), (DAY, DAY), self.bodies, {}, time.monotonic() + 10,
                       fetch_class=fetch_class)

    def test_unseen_employers_and_act_urls_come_only_from_the_publisher(self):
        cases = (('Instituto das Águas Claras', 'Presidência do Conselho de Bacias', '142', 'Autorizar a abertura de novo'),
                 ('Fundação de Pesquisa Costeira', 'Secretaria de Pesquisa Marítima', '983', 'Fica autorizada a realização de'))
        for name, issuer, number, verb in cases:
            with self.subTest(name=name):
                title = f'RESOLUÇÃO Nº {number}, DE 3 DE JULHO DE 2026'
                slug = f'resolucao-{number}-7782{number}'
                clause = f'{verb} concurso público para provimento de cargos no quadro de pessoal da {name}.'
                self.row.update(urlTitle=slug, title=title, hierarchyStr=issuer, content=clause)
                raw = article(clause,issuer=issuer).replace(TITLE.encode(),title.encode())
                result = self.scan(raw)
                found, = result['official_acts']
                self.assertEqual(result['gaps'], [])
                self.assertEqual((found['beneficiary']['name'],found['identity']['identifier']), (name,number))
                self.assertEqual(found['source']['url'], 'https://www.in.gov.br/web/dou/-/' + slug)
                self.assertEqual(replay_authorization(result,found,self.bodies),found)

    def test_extra_edition_passes_full_scan_and_exact_body_replay(self):
        raw = article()
        result = self.scan(raw)
        self.assertEqual(result['state'], 'checked')
        self.assertEqual(result['gaps'], [])
        evidence, = result['official_acts']
        proof, = result['official_act_proofs']
        self.assertEqual((evidence['identity']['identifier'], evidence['beneficiary']['name'], evidence['lifecycle']),
                         ('5508', EMPLOYER, 'authorized'))
        self.assertEqual(proof['certified_url'].split('jornal=')[1], '613&pagina=11')
        self.assertEqual(proof['article_digest'], digest(raw))
        document = (self.bodies / evidence['source']['document_digest']).read_bytes()
        self.assertIn(CLAUSE.encode(), document)
        refreshed = self.scan(raw + b'<aside>New publisher banner</aside>')
        alternate, = refreshed['official_acts']
        self.assertEqual(alternate['source']['document_digest'], evidence['source']['document_digest'])
        self.assertNotEqual(alternate['source']['proof_id'], evidence['source']['proof_id'])
        self.assertEqual(replay_authorization(result, evidence, self.bodies), evidence)
        fake = deepcopy(evidence)
        fake['beneficiary']['name'] = 'Receita Federal do Brasil'
        with self.assertRaisesRegex(ValueError, 'does not replay exactly'):
            replay_authorization(result, fake, self.bodies)

    def test_parenthesized_acronym_replays_as_the_established_hyphenated_employer(self):
        for name, acronym in (('Fundação Escola Nacional de Administração Pública', 'Enap'),
                              ('Fundação Joaquim Nabuco', 'FUNDAJ'),
                              ('Agência de Pesquisa Costeira', 'APC')):
            with self.subTest(name=name):
                original = CLAUSE.replace(EMPLOYER, f'{name} ({acronym}), conforme o Anexo')
                equivalent = _employer(original.replace(f'({acronym})', f'- {acronym}'))
                result = self.scan(article(original))
                evidence, = result['official_acts']
                self.assertEqual(evidence['beneficiary'], equivalent)
                self.assertEqual(replay_authorization(result, evidence, self.bodies), evidence)

    def test_does_not_accept_parenthetical_commentary_or_competing_employers(self):
        for name in ('Agência de Pesquisa Costeira (ver Anexo)', 'Agência de Pesquisa Costeira (ANEXO)',
                     'Agência de Pesquisa Costeira (APC) e no quadro de pessoal da Fundação do Norte (FN)',
                     'Agência de Pesquisa Costeira (APC) (ANEXO)'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                _employer(CLAUSE.replace(EMPLOYER, name))

    def test_coordinated_employers_cannot_replay_as_one_institution(self):
        clause = 'Autorizar a realização de concurso público para o provimento de cargos da '
        for join in (' e do ', ', e do '):
            with self.subTest(join=join):
                result = self.scan(article(clause + 'Agência de Navegação' + join + 'Instituto de Botânica.'))
                self.assertEqual((result['state'], result['official_acts'], result['official_act_proofs']),
                                 ('partial', [], []))
                self.assertIn('ambiguous coordinated employers', result['gaps'][0]['reason'])
        name = 'Instituto Brasileiro de Geografia e Estatística'
        result = self.scan(article(CLAUSE.replace(EMPLOYER, name)))
        evidence, = result['official_acts']
        self.assertEqual(replay_authorization(result, evidence, self.bodies)['beneficiary']['name'], name)

    def test_legacy_proof_enriches_from_original_bytes_before_catalog_linking(self):
        from rebuild.listings.range_dou_authorizations import _qualified, _receipt, replay_catalog_authorization

        allocation = (b'<p>ANEXO</p><table><tr><td>Cargo</td><td>Total de Vagas</td></tr>'
                      b'<tr><td>Analista</td><td>17</td></tr><tr><td>TOTAL</td><td>17</td></tr></table>')
        raw = article().replace(b'</div>\n  <div class="informacao',allocation+b'</div>\n  <div class="informacao')
        result = self.scan(raw)
        publication, = result['publications']
        receipt = next(row for row in result['requests'] if row['url']==ARTICLE)
        digest_on_file = result['official_act_proofs'][0]['listing_digest']
        legacy, proof, _ = _qualified(publication,DAY,_receipt(ARTICLE,receipt,raw,'text/html'),digest_on_file,'conduct',1)
        result.update(official_acts=[legacy],official_act_proofs=[proof])
        self.assertNotIn('authorized_roles',legacy['facts'])
        self.assertEqual(replay_authorization(result,legacy,self.bodies),legacy)
        catalog = replay_catalog_authorization(result,legacy,self.bodies)
        self.assertEqual(catalog['facts']['authorized_roles'],[{'title':'Analista','vacancies':17}])
        self.assertEqual(catalog['source'],legacy['source'])
        self.assertNotIn('authorized_roles',legacy['facts'])

    def test_numbered_heading_can_have_slash_before_issuer_designation(self):
        heading = TITLE.replace('PORTARIA MGI', 'PORTARIA/MGI')
        self.row['title'] = heading
        result = self.scan(article().replace(TITLE.encode(), heading.encode()))
        evidence, = result['official_acts']
        self.assertEqual(evidence['identity']['identifier'], '5508')

    def test_preparatory_authority_is_its_own_stage(self):
        preparatory = ('Autoriza a adoção das providências preparatórias destinadas à realização de concurso público '
                       'para provimento de cargos no quadro de pessoal do ' + EMPLOYER + '.')
        self.row['content'] = preparatory
        result = self.scan(article(preparatory))
        evidence, = result['official_acts']
        self.assertEqual((evidence['beneficiary']['name'], evidence['lifecycle']), (EMPLOYER, 'preparatory'))

    def test_shared_authorization_is_retained_once_next_to_single_employer(self):
        for allocation in ('distribuídos nos quadros de pessoal dos seguintes órgãos',
                           'distribuídos entre as entidades'):
            with self.subTest(allocation=allocation):
                clause = ('Autorizar a realização de concurso público para o provimento de nove cargos, '
                          f'conforme especificado no Anexo desta Portaria, {allocation}: '
                          'I - Instituto de Botânica: quatro cargos; II - Agência de Navegação: cinco cargos.')
                heading = TITLE.replace('5.508', '5.509')
                row = dict(self.row, title=heading, urlTitle='portaria-mgi-5.509-716755305')
                raw = article(clause).replace(TITLE.encode(), heading.encode()).replace(
                    b'</div>\n  <div class="informacao', b'<p>ANEXO</p><p>Distribuicao</p></div>\n  <div class="informacao')
                result = self.scan(article(), ((row, raw),))
                self.assertEqual((result['state'], result['gaps']), ('checked', []))
                self.assertEqual([act['beneficiary']['name'] for act in result['official_acts']], [EMPLOYER])
                item, = result['unallocated_authorizations']
                self.assertNotIn('beneficiary', item)
                self.assertEqual(item['reason'], 'allocation_across_beneficiaries_in_annex')
                self.assertEqual(item['facts']['official_clause'], clause)
                self.assertEqual(item['proof']['article_digest'], digest(raw))
                self.assertEqual(replay_unallocated_authorization(result, item, self.bodies), item)
                repeated = self.scan(article(), ((row, raw),))
                self.assertEqual(repeated['unallocated_authorizations'], [item])
                item['facts']['official_clause'] = 'wrong original'
                with self.assertRaisesRegex(ValueError, 'does not replay exactly'):
                    replay_unallocated_authorization(result, item, self.bodies)

    def test_shared_authorization_without_cited_annex_remains_a_gap(self):
        clause = ('Autorizar a realização de concurso público para o provimento de nove cargos '
                  'distribuídos nos quadros de pessoal dos seguintes órgãos: I - Instituto de Botânica.')
        result = self.scan(article(clause))
        self.assertEqual((result['official_acts'], result['unallocated_authorizations']), ([], []))
        self.assertIn('lacks its cited annex', result['gaps'][0]['reason'])

    def test_unsupported_article_or_mismatched_locator_creates_gap(self):
        cases = ((article('Fica autorizada a nomeação de candidatos aprovados.'), 'Article 1'),
                 (article(CLAUSE, issuer='Órgão diferente'), 'exact listing'),
                 (article(CLAUSE, link_page='12'), 'printed starting page'),
                 (article('Fica autorizada a realização de concurso público.'), 'one employer'))
        for raw, message in cases:
            with self.subTest(message=message):
                result = self.scan(raw)
                self.assertEqual((result['state'], result['official_acts']), ('partial', []))
                gap, = result['gaps']
                self.assertEqual(gap['stage'], 'original_article')
                self.assertIn(message, gap['reason'])
