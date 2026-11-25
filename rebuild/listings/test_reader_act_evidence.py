"""Exercise the shared original-act boundary against public reader output."""

from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase

from rebuild.institutions.source import digest
from rebuild.listings.reader_act_evidence import replay
from rebuild.listings.reader_municipal_opening import qualify
from rebuild.listings.range_http import retain
from rebuild.listings.test_range_sigpub import ORIGINAL, ROUTE, SCOPE, listing, observer_for, original_card, search_root


DAY = date(2026, 11, 23)
TEXT = ('Edital de concurso público nº 004/2026, de 20 de novembro de 2026. '
        'A Prefeitura de Exemplo, no uso de suas atribuições, torna pública a realização de concurso público '
        'para provimento de cargos efetivos. Exemplo, 20 de novembro de 2026.')
SOURCE = dict(url=ORIGINAL, document_digest='d' * 64, proof_id='a' * 64)


class ReaderActEvidenceTests(TestCase):
    def capture(self, directory):
        root = dict(id='synthetic-source', kind='publication_directory', scope=SCOPE, branch='executive')
        profile = dict(adapter='sigpub', entity_route=ROUTE, hosts=['www.diariomunicipal.com.br'])
        target = dict(root=root, url=search_root(ROUTE), profile=profile,
                      publisher_evidence=dict(ROUTE, verification='sigpub_entity_and_dated_article'))
        raw = ('<div class="materia">' + TEXT + '</div>').encode()
        fetch = observer_for(listing(DAY, card=original_card(DAY)), raw)
        payload = fetch((root, target['url'], profile, DAY), (DAY, DAY), directory, {}, monotonic() + 5)
        return target, payload, raw

    def test_reader_replays_card_and_original_and_preserves_exact_act_identity(self):
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            target, payload, raw = self.capture(directory)
            item, = payload['publications']
            evidence = replay(payload, item, directory, target)
            self.assertEqual(evidence, replay(payload, item, directory, target))
            self.assertEqual(evidence['lifecycle'], 'edital_published')
            self.assertEqual(evidence['identity']['identifier'], '4/2026')
            self.assertEqual(evidence['identity']['signed_on'], '2026-11-20')
            self.assertEqual(evidence['source']['document_digest'], digest(raw))
            self.assertEqual(evidence['facts'], {'it_status': 'unresolved'})

    def test_wrong_entity_or_detached_original_cannot_publish(self):
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            target, payload, _ = self.capture(directory)
            item, = payload['publications']
            other = dict(target, publisher_evidence=dict(target['publisher_evidence'], entity_id='19'))
            with self.assertRaisesRegex(ValueError, 'qualification'):
                replay(payload, item, directory, other)
            for row in payload['requests']:
                if row['url'] == ORIGINAL:
                    row['parent'] = target['url']
            with self.assertRaisesRegex(ValueError, 'enrolled official root'):
                replay(payload, item, directory, target)

    def test_stale_text_or_replaced_original_cannot_publish(self):
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            target, payload, _ = self.capture(directory)
            item, = payload['publications']
            replaced = dict(item, text_sha256=digest(b'false declaration'))
            payload.update(original_documents=[replaced], publications=[replaced])
            with self.assertRaisesRegex(ValueError, 'text differs'):
                replay(payload, replaced, directory, target)
            (directory / item['document_sha256']).write_bytes(b'<p>Changed bytes</p>')
            with self.assertRaisesRegex(ValueError, 'digest'):
                replay(payload, replaced, directory, target)

    def test_secondary_and_ambiguous_acts_are_held(self):
        variants = (TEXT.replace('Edital de concurso', 'Retificação do Edital de concurso'),
                    TEXT.replace('no uso', 'do Sul, no uso').replace('Exemplo, do Sul', 'Exemplo do Sul'),
                    TEXT.replace('cargos efetivos', 'contratação temporária'),
                    TEXT.replace('20 de novembro', '27 de novembro'),
                    TEXT.replace('Exemplo, 20 de novembro', 'Exemplo, 21 de novembro'),
                    TEXT.replace('torna pública', 'solicita'),
                    TEXT.replace('A Prefeitura de Exemplo,', 'A fundação, em parceria com a Prefeitura de Exemplo,'),
                    TEXT.replace('a realização de concurso', 'a realização de licitação vinculada a concurso'),
                    TEXT.replace('Edital de concurso público', 'Edital nº 12/2025. Edital de concurso público'))
        for variant in variants:
            with self.subTest(variant=variant), self.assertRaises(ValueError):
                qualify(SCOPE, ROUTE['label'], variant, DAY, SOURCE)

    def test_publisher_aliases_agree_and_municipal_powers_stay_distinct(self):
        identities = [qualify(SCOPE, label, TEXT, DAY, SOURCE)['identity'] for label in
                      ('Município de Exemplo', 'Prefeitura de Exemplo', 'Prefeitura Municipal de Exemplo')]
        self.assertEqual(identities, [identities[0]] * 3)
        legislative = SCOPE.replace('executive','legislative')
        council = qualify(legislative, 'Câmara Municipal de Exemplo', TEXT.replace('Prefeitura','Câmara Municipal'),
                          DAY, SOURCE)
        self.assertNotEqual(identities[0]['issuer_id'], council['identity']['issuer_id'])
        with self.assertRaisesRegex(ValueError, 'direct municipal issuer'):
            qualify(SCOPE, 'Instituto de Previdência de Exemplo', TEXT, DAY, SOURCE)

    def test_unnumbered_amendment_requires_operative_parent_date_and_printed_publication_code(self):
        text = ('Retificação do Edital nº 04/2026, de 20 de novembro de 2026. Concurso público para cargos efetivos. '
                'O Prefeito do Município de Exemplo, no uso de suas atribuições, decide retificar o '
                'Edital nº 004/2026, de 20 de novembro de 2026. Altera o item 6. Exemplo/MG, 22 de novembro de 2026. '
                'Código Identificador: 12345678')
        parent = qualify(SCOPE, ROUTE['label'], TEXT, DAY, SOURCE)
        amended = qualify(SCOPE, ROUTE['label'], text, DAY, SOURCE)
        self.assertEqual((amended['references'], amended['identity']['signed_on']), ([parent['identity']], '2026-11-22'))
        self.assertEqual((amended['identity']['kind'], amended['identity']['identifier']), ('retificacao', '12345678'))
        self.assertIsNone(amended['lifecycle'])
        for bad in (text.replace('004/2026','002/2026'), text.replace('12345678','84561239'),
                    text.replace('004/2026, de 20','004/2026, de 19'), text.replace('Exemplo/MG,','Outra cidade/MG,'),
                    text.replace('Exemplo/MG,','Exemplo/SP,'),
                    text.replace('decide retificar', 'cita'), 'Revogação da '+text,
                    text.replace('Prefeito do Município de Exemplo,','Procurador,')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                qualify(SCOPE, ROUTE['label'], bad, DAY, SOURCE)

    def test_operative_convocation_requires_explicit_parent_and_keeps_stage(self):
        call = ('Convocação. Edital nº 7/2026, de 22 de novembro de 2026. Concurso público para cargo efetivo. '
                'A Prefeitura de Exemplo, no uso de suas atribuições, convoca os candidatos do concurso '
                'regido pelo Edital nº 4/2026, de 20 de novembro de 2026.')
        act = qualify(SCOPE, ROUTE['label'], call, DAY, SOURCE)
        self.assertEqual(act['references'][0], qualify(SCOPE, ROUTE['label'], TEXT, DAY, SOURCE)['identity'])
        self.assertIsNone(act['lifecycle'])
        for bad in (call.replace('regido pelo','citado no'), call.replace('convoca os candidatos','informa'),
                    call + ' Também regido pelo edital nº 5/2026, de 21 de novembro de 2026.'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                qualify(SCOPE, ROUTE['label'], bad, DAY, SOURCE)

    def test_ordinary_municipal_archive_uses_the_same_opening_policy(self):
        root_url = 'https://exemplo.mg.gov.br/diario-oficial'
        url = root_url + '/23-11-2026/12/edital'
        label = ROUTE['label']
        profile = dict(protocol='municipal-html-diary', adapter='portal', publisher_names=['prefeitura de exemplo'],
                       issuer_pattern=r'prefeitura de exemplo,')
        registry = dict(profile=profile, root=root_url, verification='municipal_archive_dated_html_original')
        listing_html = (f'<div class="news-box"><ul class="news-meta"><li>23/11/2026</li></ul>'
                        f'<a href="{url}">O edital</a></div>').encode()
        metadata = dict(datePublished=DAY.isoformat(), headline='Edital', articleSection='Diário Oficial',
                        publisher=dict(name=label,url='https://exemplo.mg.gov.br'))
        metadata.update({'@type':'Article','mainEntityOfPage':{'@id':url}})
        article = (f'<script type="application/ld+json">{json.dumps(metadata)}</script>'
                   '<div class="news-details"><div class="new-txt"><ul class="news-meta"><li>23/11/2026</li></ul>'
                   '<h1 class="titulo-publicacao">Edital</h1></div>'
                   f'<div class="new-txt">{TEXT}</div></div>').encode()
        self.check_alternate(root_url, root_url, listing_html, url, article, profile, registry)

    def test_shared_association_archive_replays_its_own_listing_fields(self):
        from rebuild.listings.source_amm_mt import entity_root, ORIGIN
        issuer = dict(entity_id='58', short='pref. exemplo', label=ROUTE['label'])
        root_url, url = entity_root('58'), ORIGIN + 'publicacao/8721/'
        listing_url = root_url + '&dates=' + DAY.isoformat()
        listing_html = (f'<select name="e" id="id_e"><option value="58" selected data-full="{issuer["label"]}">'
                        'Pref. Exemplo</option></select><input id="id_dates" value="2026-11-23">'
                        '<ol id="publications-list"><li><a href="/publicacao/8721/" title="Visualizar essa publicação.">'
                        f'<div class="entity-title">{issuer["label"]}</div><span class="date" '
                        'title="Publicado em: 23 de Novembro de 2026">23/11/26</span></a></li></ol>').encode()
        article = (f'<a href="/edicoes/?dates={DAY.isoformat()}" title="Edição relacionada a essa publicação">Edição</a>'
                   '<article id="publication-info"><strong class="entity-title">Pref. Exemplo</strong>'
                   f'<div id="publication-text">{TEXT}</div></article>').encode()
        profile = dict(adapter='portal', protocol='amm-mt-entity-daily', entity=issuer)
        self.check_alternate(root_url, listing_url, listing_html, url, article, profile,
                             dict(issuer, verification='amm_mt_entity_and_dated_original'))

    def check_alternate(self, root_url, listing_url, listing_html, url, article, profile, registry):
        root = dict(id='synthetic-reader', kind='publication_directory', scope=SCOPE,branch='executive')
        target = dict(url=root_url, root=root, profile=profile, publisher_evidence=registry)
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            source = dict(url=url, kind='html_article', date=DAY.isoformat(),
                          document_sha256=retain(directory, article), text_sha256=digest(TEXT.encode()))
            receipts = [dict(url=listing_url,parent=None if listing_url==root_url else root_url,method='GET',
                             status=200,sha256=retain(directory,listing_html)),
                        dict(url=url,parent=listing_url,method='GET',status=200,sha256=source['document_sha256'])]
            if listing_url != root_url:
                receipts.append(dict(url=root_url,parent=None,method='GET',status=200,sha256=retain(directory,b'archive')))
            payload = dict(root=root,root_url=root_url,adapter='portal',day=DAY.isoformat(),
                           requests=receipts,publications=[source],original_documents=[source])
            act = replay(payload,source,directory,target)
            self.assertEqual(act['identity'],qualify(SCOPE,ROUTE['label'],TEXT,DAY,SOURCE)['identity'])
