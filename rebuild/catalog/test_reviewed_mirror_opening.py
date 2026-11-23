"""Exercise mirrored Diário proof and signed notice replay."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from uuid import uuid4

import psycopg

from .delivery_outbox import _entry
from .notice_handoff_links import component_download, opening_download
from .reviewed_mirror_opening import _verify_printed, deliver
from rebuild.events.test_act_snapshots import evidence
from rebuild.institutions.source import digest


class PrintedMirrorTest(TestCase):
    def test_native_download_must_share_the_exact_document_row(self):
        root = 'https://example.gov.br/'
        policy = {'version':1, 'scopes':[{'id':'directory','url':root,'kind':'institution'}], 'edges':[]}
        html = b'''<div class="docman_document"><a data-id="5" href="/opening">Edital</a>
            <a data-id="5" href="/download">Baixar</a></div>
            <div class="docman_document"><a data-id="6" href="/other">Outro edital</a></div>'''
        ref = {'url':root + 'opening', 'listing_url':root + 'concursos'}
        self.assertEqual(component_download(html, ref, root + 'download', policy), '5')
        self.assertIsNone(component_download(html, ref, root + 'other', policy))

    def test_discover_download_without_binding_neighboring_row(self):
        root = 'https://example.gov.br/'
        policy = {'version': 1, 'scopes': [{'id': 'directory', 'url': root, 'kind': 'institution'}], 'edges': []}
        html = (b'<div class="docman_document"><a href="/opening">Edital</a>'
                b'<a data-id="10" href="/opening-download">Download</a></div>'
                b'<div class="docman_document"><a data-id="11" href="/different">Other</a></div>')
        with TemporaryDirectory() as work:
            blobs = Path(work)
            sha = digest(html)
            (blobs / sha).write_bytes(html)
            ref = {'url': root + 'opening', 'listing_url': root + 'concursos', 'listing_sha256': sha}
            self.assertEqual(opening_download(blobs, ref, policy), root + 'opening-download')

    def test_rejects_wrong_edition_locator_and_neighboring_edital(self):
        review = dict(signed_on='2026-05-13', published_on='2026-05-14', edition='90', page='8',
                      issuer='Instituto de Exemplo', required_text=['Concurso Público'])
        page = ('Seção 3 Nº 90, quinta-feira, 14 de maio de 2026\n'
                'EDITAL Nº 31, DE 13 DE MAIO DE 2026\n'
                'Concurso Público Instituto de Exemplo\n'
                'www.in.gov.br/autenticidade.html, pelo código 05302026051400008\n')
        _verify_printed(review, [page], '31/2026')
        with self.assertRaisesRegex(ValueError, 'differs'):
            _verify_printed(review, [page], '32/2026')
        with self.assertRaisesRegex(ValueError, 'exact issue'):
            _verify_printed({**review, 'page':'9'}, [page], '31/2026')


@skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'Isolated migrated database required')
class SignedMirrorDeliveryTest(TestCase):
    def test_rollback_on_preview_and_idempotent_opening_with_two_notices(self):
        opening = evidence(uuid4().hex, stage='edital_published')
        opening['identity']['kind'] = 'edital'
        notices = [
            dict(title='Aviso ' + str(n), published_on='2026-11-10', sha256='a' * 64,
                 source_url=f'https://example.gov.br/notice-{n}')
            for n in (1, 2)
        ]
        with psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True) as db:
            with db.transaction(force_rollback=True):
                dry = deliver(db, opening, notices, dry_run=True)
                current = deliver(db, opening, notices)
                self.assertNotEqual(dry['contest_id'], current['contest_id'])
                self.assertEqual({item['contest_id'] for item in current['notices']}, {current['contest_id']})
                last = current['notices'][-1]
                self.assertEqual(len(_entry(db, last['sequence']).message['payload']['acts']), 3)
                replayed = deliver(db, opening, notices)
                self.assertEqual({item['status'] for item in [replayed['opening'], *replayed['notices']]}, {'replayed'})
                self.assertEqual({item['sequence'] for item in replayed['notices']}, {last['sequence']})
