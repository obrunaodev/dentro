"""Require the exact statewide Diário original before municipal signed intake."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase

from rebuild.listings import range_sp_doe, reader_act_evidence, reader_sp_doe, source_sp_doe as source
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from rebuild.listings.test_source_sp_doe import CITY, DAY, HOSTS, LISTING, _json, _original, _row, _summary


SCOPE = 'municipal:executive:35:3509700'
OPENING = ('<p>Edital de abertura nº 01/2026. A Prefeitura Municipal de Campos do Jordão, '
           'no uso de suas atribuições, torna pública a abertura do concurso público nº 01/2026 '
           'para provimento de cargos efetivos. Campos do Jordão/SP, 23 de novembro de 2026.</p>')


def _fixture(folder):
    row = _row('executive')
    listing = _summary([row])
    act, = source.listing(DAY, listing)
    document = _json(act.url, dict(_original(row), content=OPENING))
    root = {'id': 'sp-doe-fixture', 'kind': 'publication_directory', 'scope': SCOPE, 'branch': 'executive'}
    profile = {'adapter': 'portal', 'protocol': source.PROTOCOL, 'hosts': HOSTS,
               'entity': {'city': CITY, 'branch': 'executive', 'issuer_id': row['thirdLevelSectionId']}}
    responses = {source.ROOT: Response(source.ROOT, 'Diário Oficial do Estado de São Paulo'.encode(), 200, {}),
                 LISTING: listing, act.url: document}

    def network(url, *args, **kwargs):
        return responses[url]

    fetch = OfficialFetch(source.ROOT, profile, folder, monotonic() + 20, network=network)
    payload = range_sp_doe.scan(source.ROOT, DAY, fetch, profile)
    payload.update(root=root, root_url=source.ROOT, day=str(DAY), adapter='portal', requests=fetch.receipts)
    proof = source.proof(act, SCOPE, document, listing, folder)
    return payload, {'root': root, 'url': source.ROOT, 'profile': profile, 'publisher_evidence': proof}


class SignedSpDoeReaderTests(TestCase):
    def test_reconstructs_original_and_keeps_the_public_article_locator(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            payload, target = _fixture(folder)
            item, = payload['publications']
            signed = reader_act_evidence.replay(payload, item, folder, target)
            self.assertEqual(signed['identity']['identifier'], '1/2026')
            self.assertEqual(signed['identity']['signed_on'], '2026-11-23')
            self.assertEqual(signed['source']['url'], item['public_url'])
            self.assertEqual(signed['source']['document_digest'], item['document_sha256'])

    def test_changed_edge_locator_checksum_or_authority_blocks_replay(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            payload, target = _fixture(folder)
            item, = payload['publications']
            for path in (source.ROOT, LISTING, item['url']):
                changed = deepcopy(payload)
                for receipt in changed['requests']:
                    if receipt['url'] == path:
                        receipt['parent'] = 'https://other.example.gov.br'
                with self.subTest(path=path), self.assertRaises(ValueError):
                    reader_sp_doe.reconstruct(changed, item, folder, target)
            for key, value in (('public_url', source.ROOT), ('auth_code', '2026.11.24.3.1.1.1.9.1234567'),
                               ('document_sha256', '0' * 64), ('text_sha256', '0' * 64)):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    reader_sp_doe.reconstruct(payload, {**item, key: value}, folder, target)
            target['profile']['entity']['branch'] = 'legislative'
            with self.assertRaises(ValueError):
                reader_sp_doe.reconstruct(payload, item, folder, target)

    def test_replay_rejects_changed_http_media_and_original_bytes(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            payload, target = _fixture(folder)
            item, = payload['publications']
            for url in (LISTING, item['url']):
                for media in ('text/html', None):
                    changed = deepcopy(payload)
                    receipt = next(row for row in changed['requests'] if row['url'] == url)
                    receipt['content_type'] = media
                    with self.subTest(url=url, media=media), self.assertRaises(ValueError):
                        reader_sp_doe.reconstruct(changed, item, folder, target)
            (folder / item['document_sha256']).write_bytes(b'{"fake":true}')
            with self.assertRaisesRegex(ValueError, 'bytes differ'):
                reader_sp_doe.reconstruct(payload, item, folder, target)
