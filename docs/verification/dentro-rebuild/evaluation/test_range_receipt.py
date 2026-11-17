"""Exercise the independent evaluator with synthetic sealed exports."""
import base64
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from range_receipt import DOM, MG, DatedListing, archive_pdf, assess, canonical, digest, historical_handoff_match


DAY = '2026-10-04'
ROOT = 'https://dom-web.pbh.gov.br/'
LOOKUP = f'{DOM}/edicoes/buscarpublicacaopordata?data={DAY}'
SUMMARY = f'{DOM}/edicoes/1/sumario'
ACT = f'{ROOT}visualizacao/ato/55'


class HistoricalHandoffTest(unittest.TestCase):
    def check_fgv(self, body, **changes):
        root = 'https://conhecimento.fgv.br/concurso/example'
        url = 'https://conhecimento.fgv.br/file.pdf'
        pdf = 'c' * 64
        approved = {'title': 'Notice', 'lane': 'federal', 'publication_date': DAY, 'listing_url': root,
                    'official_url': url, 'listing_sha256': 'a' * 64,
                    'attachments': [{'sha256': pdf, 'status': 'acquired'}]}
        proof = DatedListing(body).proof(root, url, 'Notice', DAY)
        evidence = {'lane': 'federal', 'date': DAY, 'url': url, 'listing_url': root, 'listing_sha256': digest(body),
                    'dated_listing': proof, 'pdf_sha256': [pdf], 'download_status': 'acquired', **changes}
        return historical_handoff_match(approved, evidence)

    def test_fgv_mutable_surrounding_bytes_preserve_exact_publication(self):
        row = (b'<div class="paragraph paragraph--type--texto-data">'
               b'<time datetime="2026-10-04T12:00:00Z"></time><p><a href="/file.pdf">Notice</a></p></div>')
        one = self.check_fgv(row + b'<footer>old menu</footer>')
        two = self.check_fgv(row + b'<footer>new menu</footer>')
        self.assertNotEqual(one['listing_sha256'], two['listing_sha256'])
        self.assertEqual(two['verification'], 'dated_listing_and_matching_pdf')
        for wrong in ({'url': 'https://conhecimento.fgv.br/other.pdf'}, {'listing_url': 'https://conhecimento.fgv.br/other'},
                      {'lane': 'mg_state'}, {'date': '2026-10-05'}, {'pdf_sha256': ['d' * 64]}):
            with self.subTest(wrong=wrong):
                self.assertIsNone(self.check_fgv(row, **wrong))
        moved_date = row.replace(b'<time', b'</div><div><time')
        self.assertIsNone(self.check_fgv(moved_date))

    def test_docman_requires_the_same_component_native_id_and_date_published(self):
        listing = 'https://www.icb.ufmg.br/event'
        url = listing + '/1700-file'
        row = (b'<div class="docman_document" itemscope itemtype="https://schema.org/CreativeWork">'
               b'<a href="/event/1700-file" data-id="1700">Notice</a>'
               b'<time itemprop="datePublished" datetime="2026-10-04T12:00:00Z"></time>'
               b'<time itemprop="dateModified" datetime="2026-10-12T12:00:00Z"></time>106 downloads</div>')
        proof = DatedListing(row).proof(listing, url, 'Notice', DAY)
        self.assertEqual(proof['provider_id'], '1700')
        self.assertIsNone(DatedListing(row.replace(b'datePublished', b'dateModified')).proof(listing, url, 'Notice', DAY))
        self.assertIsNone(DatedListing(row.replace(b'</div>', b'<a data-id="1705" href="/other">Other</a></div>')).proof(
            listing, url, 'Notice', DAY))


class ReceiptTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bodies = self.root / 'bodies'
        self.bodies.mkdir()
        self.file = self.root / 'checkpoints.jsonl'

    def write(self, raw):
        key = digest(raw)
        (self.bodies / key).write_bytes(raw)
        return key

    def response(self, url, parent, payload):
        body = payload if isinstance(payload, bytes) else canonical(payload)
        return {'url': url, 'parent': parent, 'method': 'GET', 'status': 200, 'sha256': self.write(body),
                'bytes': len(body), 'cached': False}

    def dom(self):
        return {'root': {'id': 'bh-publication'}, 'root_url': ROOT, 'adapter': 'dom', 'day': DAY,
                'state': 'checked', 'window': [DAY, '2026-10-05'], 'gaps': [], 'editions': [{'id': 1}],
                'publications': [{'url': ACT, 'date': DAY, 'listing_url': SUMMARY, 'publication_id': '55', 'edition_id': 1}],
                'requests': [self.response(ROOT, None, b'official portal'),
                             self.response(LOOKUP, ROOT, {'success': True, 'data': [{'id': 1, 'dt_publicacao': DAY}]}),
                             self.response(SUMMARY, LOOKUP, {'success': True, 'data': [{'id': 55, 'tipo': 'A'}]})]}

    def evaluate(self, result, **options):
        payload = {'run_id': '1' * 64, 'input_digest': '2' * 64, 'receipt_digest': digest(canonical(result)),
                   'attempt': 1, 'result': result}
        self.file.write_bytes(canonical(payload) + b'\n')
        return assess(self.file, self.bodies, **options)

    def test_native_dom_identity_and_pending_day(self):
        summary = self.evaluate(self.dom())
        self.assertEqual(summary['stable_publications'], {'dom': 1})
        self.assertEqual(summary['publisher_days'][DAY]['dom']['publisher_listing'], 'complete')
        self.assertEqual(summary['states'], {'checked': 1, 'pending': 1})
        self.assertEqual(summary['retained_body_files_verified'], 3)
        self.assertNotIn('historical_comparison', summary)

    def test_rehashes_body_and_also_rejects_unrooted_or_forged_act(self):
        with self.subTest('modified body'):
            row = self.dom()
            (self.bodies / row['requests'][-1]['sha256']).write_bytes(b'wrong')
            with self.assertRaisesRegex(ValueError, 'Body SHA-256 mismatch'):
                self.evaluate(row)
        with self.subTest('absent body'):
            row = self.dom()
            (self.bodies / row['requests'][-1]['sha256']).unlink()
            with self.assertRaisesRegex(ValueError, 'Missing retained body'):
                self.evaluate(row)
        with self.subTest('forward reference'):
            row = self.dom()
            row['requests'][1], row['requests'][2] = row['requests'][2], row['requests'][1]
            with self.assertRaisesRegex(ValueError, 'Unrooted HTTP request'):
                self.evaluate(row)
        with self.subTest('out-of-scope URL'):
            row = self.dom()
            row['publications'][0]['url'] = 'https://dom-web.pbh.gov.br@fake.example.org/visualizacao/ato/55'
            with self.assertRaisesRegex(ValueError, 'canonical public HTTPS'):
                self.evaluate(row)
        with self.subTest('fabricated act'):
            row = self.dom()
            row['publications'][0].update(publication_id='99', url=f'{ROOT}visualizacao/ato/99')
            with self.assertRaisesRegex(ValueError, 'act absent'):
                self.evaluate(row)

    def test_malformed_independent_summary_stays_partial(self):
        row = self.dom()
        row['requests'][1] = self.response(LOOKUP, ROOT, {'success': True, 'data': [
            {'id': 1, 'dt_publicacao': DAY}, {'id': 2, 'dt_publicacao': DAY}]})
        row['requests'].append(self.response(f'{DOM}/edicoes/2/sumario', LOOKUP, b'bad publisher response'))
        row.update(state='partial', editions=[{'id': 1}, {'id': 2}], gaps=[{'reason': 'unsupported'}])
        summary = self.evaluate(row)
        self.assertEqual(summary['states'], {'partial': 1, 'pending': 1})
        self.assertEqual(summary['publisher_days'][DAY]['dom']['publisher_listing'], 'incomplete')
        self.assertEqual(summary['stable_publications'], {'dom': 1})

    def test_verified_empty_mg_and_unseen_historical_fence(self):
        root = 'https://www.jornalminasgerais.mg.gov.br/'
        lookup = f'{MG}ObterEdicaoPorDataPublicacao?dataPublicacao={DAY}'
        row = {'root': {'id': 'mg-publication'}, 'root_url': root, 'adapter': 'mg-jornal', 'day': DAY,
               'state': 'empty', 'window': [DAY, DAY], 'gaps': [], 'editions': [], 'publications': [],
               'requests': [self.response(root, None, b'official portal'),
                            self.response(lookup, root, {'dados': None, 'erros': []})]}
        summary = self.evaluate(row)
        self.assertEqual(summary['publisher_days'][DAY]['mg-jornal']['publisher_listing'], 'complete')
        with self.assertRaisesRegex(ValueError, 'Historical labels apply only'):
            self.evaluate(row, historical=True)

    def test_bad_payload_digest_is_rejected_before_body_access(self):
        row = self.dom()
        self.file.write_bytes(canonical({'run_id': '1' * 64, 'receipt_digest': '2' * 64, 'result': row}) + b'\n')
        with self.assertRaisesRegex(ValueError, 'Checkpoint receipt digest differs'):
            assess(self.file, self.bodies)

    def test_mg_cms_verifies_exact_pdf_without_signer_trailer(self):
        pdf = b'%PDF-1.7\n%%EOF\n'
        header = bytes.fromhex('06092a864886f70d01070206092a864886f70d010701a08004')
        wrapped = header + bytes([len(pdf)]) + pdf + b'signer trailer'
        raw = canonical({'dados': {'arquivoCadernoPrincipal': {'arquivo': base64.b64encode(wrapped).decode()}}})
        self.assertEqual(archive_pdf(raw), pdf)
        corrupt = header + b'\x7f' + pdf
        bad = canonical({'dados': {'arquivo': base64.b64encode(corrupt).decode()}})
        with self.assertRaisesRegex(ValueError, 'incomplete PDF'):
            archive_pdf(bad)
