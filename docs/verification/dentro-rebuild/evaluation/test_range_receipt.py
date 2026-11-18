"""Exercise the independent evaluator with synthetic sealed exports."""
import base64
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from range_receipt import (ALMG_INDEX, CAMARA_INDEX, DOM, MG, TCE_ORIGIN, TJMG_INDEX, DatedListing, archive_pdf,
                           assess, canonical, daily_archive_window, decode, digest, historical_handoff_match)


DAY = '2026-10-04'
ROOT = 'https://dom-web.pbh.gov.br/'
LOOKUP = f'{DOM}/edicoes/buscarpublicacaopordata?data={DAY}'
SUMMARY = f'{DOM}/edicoes/1/sumario'
ACT = f'{ROOT}visualizacao/ato/55'


class SupplementPartitionTest(unittest.TestCase):
    def test_each_archive_verifies_its_own_edition_rows(self):
        from range_supplement_receipt import BASF, BASF_PATH, SENATE_HOME

        main = f'{CAMARA_INDEX}?diaSelecionado={DAY}'
        senate = f'{SENATE_HOME.rstrip("/")}{BASF_PATH}?datep=04%2F10%2F2026'
        row = {'root': {'id': 'federal-legislative'}, 'window': [DAY, DAY], 'gaps': [],
               'editions': [{'date': DAY, 'url': main}, {'date': DAY, 'url': senate}]}
        daily_archive_window(row, {DAY: main})
        daily_archive_window(row, {DAY: senate}, kind=BASF)
        with self.assertRaisesRegex(ValueError, 'verified daily inventory'):
            daily_archive_window(row, {DAY: main}, kind=BASF)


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
        input_digest = options.pop('input_digest', None)
        receipt_digest = digest(canonical(result))
        if input_digest is None and result['root']['id'] == 'federal-legislative':
            pinned = Path(__file__).with_name('federal_legacy_profiles.json')
            legacy = decode(pinned.read_bytes())['acc5b56']
            input_digest = digest(canonical([result['root'], result['root_url'], legacy, result['day']]))
            options.setdefault('legacy_federal_receipts', [(input_digest, receipt_digest)])
        payload = {'run_id': '1' * 64, 'input_digest': input_digest or '2' * 64, 'receipt_digest': receipt_digest,
                   'attempt': 1, 'result': result}
        self.file.write_bytes(canonical(payload) + b'\n')
        return assess(self.file, self.bodies, **options)

    def portal(self, source, root, listing, contents):
        return {'root': {'id': source}, 'root_url': root, 'adapter': 'portal', 'day': DAY,
                'state': 'checked', 'window': [DAY, '2026-10-05'], 'gaps': [], 'editions': [], 'publications': [],
                'requests': [self.response(root, None, b'official portal'), self.response(listing, root, contents)]}

    def test_almg_edition_and_page_lead_require_exact_listed_identity(self):
        listing = ALMG_INDEX + '?ini=20261004&fim=20261005&tipos=5533&tp=20&p=1'
        pdf = 'https://mediaserver.almg.gov.br/acervo/42.pdf'
        row = self.portal('mg-legislative', 'https://www.almg.gov.br/', listing,
                          {'list': {'numeroOcorrencias': 1, 'totalPaginas': 1, 'numeroPagina': 1, 'tamanhoPagina': 20,
                                    'lista': [{'id': 42, 'url': pdf, 'metadados': {'data': '2026-10-05'}}]}})
        edition = {'url': listing, 'pdf_url': pdf, 'id': 42, 'date': '2026-10-05'}
        row['editions'].append(edition)
        row['archive_coverage'] = [{'kind': 'official_gazette_edition_index', 'status': 'complete',
                                    'url': ALMG_INDEX, 'listing_urls': [listing], 'window': row['window'],
                                    'document_count': 1}]
        receipt = self.response(pdf, listing, b'%PDF-1.7\n%%EOF\n')
        row['requests'].append(receipt)
        attachment = {'url': pdf, 'pdf_sha256': receipt['sha256'], 'source_sha256': receipt['sha256'],
                      'page_text_sha256': self.write(b'Edital de concurso'), 'pages': 1}
        row['attachments'] = [attachment]
        lead = {**attachment, 'edition_id': 42, 'kind': 'page_lead', 'date': edition['date'], 'page': 1}
        row['publications'].append(lead)
        report, = self.evaluate(row)['source_days']
        self.assertEqual((report['edition_count'], report['page_leads']), (1, 1))
        for changes in ({'pdf_url': pdf.replace('42', '43')}, {'id': 43}, {'date': DAY}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'absent from its dated official index'):
                self.evaluate({**row, 'editions': [{**edition, **changes}]})
        for changes in ({'date': DAY}, {'page': 2}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'date or page'):
                self.evaluate({**row, 'publications': [{**lead, **changes}]})

    def test_almg_rejects_wrong_query_or_incomplete_reported_pagination(self):
        listing = ALMG_INDEX + '?ini=20261004&fim=20261005&tipos=5533&tp=20&p=1'
        contents = {'numeroOcorrencias': 0, 'totalPaginas': 0, 'numeroPagina': 1, 'tamanhoPagina': 20}
        root = 'https://www.almg.gov.br/'
        for url, changes, error in (
            (listing, {}, None),
            (listing.replace('20261004', '20200101'), {}, 'query differs'),
            (listing.replace('tipos=5533', 'tipos=1'), {}, 'query differs'),
            (listing.replace('p=1', 'p=3'), {}, 'query differs'),
            (listing, {'numeroOcorrencias': 21, 'totalPaginas': 2, 'lista': []}, 'pagination differs'),
            (listing, {'numeroPagina': 2}, 'pagination differs'),
        ):
            with self.subTest(url=url, changes=changes):
                row = self.portal('mg-legislative', root, url, {'list': {**contents, **changes}})
                row['archive_coverage'] = [{'kind': 'official_gazette_edition_index', 'status': 'complete',
                                            'url': ALMG_INDEX, 'listing_urls': [url], 'window': row['window'],
                                            'document_count': 0}]
                if error is None:
                    self.assertEqual(self.evaluate(row)['states'], {'checked': 1})
                else:
                    with self.assertRaisesRegex(ValueError, error):
                        self.evaluate(row)

    def test_camara_daily_digest_and_complete_pdf_inventory(self):
        listing = CAMARA_INDEX + '?diaSelecionado=' + DAY
        pdf = 'https://www.camara.leg.br/boletimadm/2026/Ba20261004.pdf'
        row = self.portal('federal-legislative', 'https://www.camara.leg.br/', listing,
                          {'resultado': [{'url': pdf + '#page=1', 'data': DAY, 'pagina': 1, 'totalPaginas': 3}],
                           'quantidadeTotal': 3})
        edition = {'url': listing, 'pdf_url': pdf, 'id': digest(pdf.encode()), 'date': DAY}
        row['editions'].append(edition)
        coverage = {'date': DAY, 'url': listing, 'sha256': row['requests'][-1]['sha256'], 'edition_count': 1}
        row['archive_coverage'] = [coverage]
        with self.assertRaisesRegex(ValueError, 'does not account for every requested date'):
            self.evaluate(row)
        row.update(state='partial', gaps=[{'date': '2026-10-05', 'reason': 'calendar unavailable'}])
        self.assertEqual(self.evaluate(row)['states'], {'partial': 1})
        second = CAMARA_INDEX + '?diaSelecionado=2026-10-05'
        row['requests'].append(self.response(second, row['root_url'], {'resultado': [], 'quantidadeTotal': 0}))
        row['archive_coverage'].append({'date': '2026-10-05', 'url': second, 'edition_count': 0,
                                        'sha256': row['requests'][-1]['sha256']})
        with self.assertRaisesRegex(ValueError, 'does not account for every requested date'):
            self.evaluate(row)
        row.update(state='checked', gaps=[])
        self.assertEqual(self.evaluate(row)['states'], {'checked': 1})
        with self.assertRaisesRegex(ValueError, 'differ from retained daily inventory'):
            self.evaluate({**row, 'editions': []})
        with self.assertRaisesRegex(ValueError, 'digest does not match'):
            self.evaluate({**row, 'archive_coverage': [{**coverage, 'sha256': 'e' * 64}]})

    def test_versioned_federal_receipt_requires_all_journal_and_bulletin_families(self):
        profiles = Path(__file__).resolve().parents[4] / 'rebuild/listings/range_sources.json'
        profile = decode(profiles.read_bytes())['profiles']['federal-legislative']
        scopes = {item['protocol']: item['archive_scope'] for item in profile['supplements']}
        listing = CAMARA_INDEX + '?diaSelecionado=' + DAY
        root = 'https://www.camara.leg.br/'
        row = self.portal('federal-legislative', root, listing, {'resultado': [], 'quantidadeTotal': 0})
        unavailable = {'reason': 'institution_archive_navigation_link_missing', 'url': root, 'stage': 'navigation'}
        gaps = [dict(unavailable, kind=kind, scope=scopes[protocol], date=DAY) for kind, protocol in (
            ('camara_journal_calendar', 'camara-journal-calendar'), ('senado_basf_calendar', 'senado-basf'))]
        gaps.extend(dict(unavailable, kind='senado_journal_index', scope=scopes['senado-journal-index'],
                         nominal_date=DAY, journal=journal) for journal in ('DSF', 'DCN'))
        row.update(archive_receipt_version=profile['archive_receipt_version'], window=[DAY, DAY], state='partial', gaps=gaps,
                   archive_coverage=[{'date': DAY, 'url': listing, 'sha256': row['requests'][-1]['sha256'], 'edition_count': 0}])
        bound = digest(canonical([row['root'], root, profile, DAY]))
        self.assertEqual(self.evaluate(row, input_digest=bound)['states'], {'partial': 1})
        for kind in ('camara_journal_calendar', 'senado_journal_index', 'senado_basf_calendar'):
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, 'do(?:es)? not account for every requested date'):
                self.evaluate(dict(row, gaps=[gap for gap in gaps if gap['kind'] != kind]), input_digest=bound)
        with self.assertRaisesRegex(ValueError, 'Senate journal calendars do not account'):
            self.evaluate(dict(row, gaps=gaps[:-1]), input_digest=bound)
        missing_version = {key: value for key, value in row.items() if key != 'archive_receipt_version'}
        with self.assertRaisesRegex(ValueError, 'version differs from its input profile'):
            self.evaluate(missing_version, input_digest=bound)
        with self.assertRaisesRegex(ValueError, 'requires an operator-approved legacy digest pair'):
            self.evaluate(missing_version, input_digest='2' * 64)

    def test_legacy_mode_requires_an_external_digest_and_rejects_unconfigured_channels(self):
        listing = CAMARA_INDEX + '?diaSelecionado=' + DAY
        root = 'https://www.camara.leg.br/'
        row = self.portal('federal-legislative', root, listing, {'resultado': [], 'quantidadeTotal': 0})
        row.update(window=[DAY, DAY], archive_coverage=[{
            'date': DAY, 'url': listing, 'sha256': row['requests'][-1]['sha256'], 'edition_count': 0,
        }])
        pinned = decode(Path(__file__).with_name('federal_legacy_profiles.json').read_bytes())
        source = digest(canonical([row['root'], root, pinned['acc5b56'], DAY]))
        original_pair = source, digest(canonical(row))
        with self.assertRaisesRegex(ValueError, 'requires an operator-approved legacy digest pair'):
            self.evaluate(row, input_digest=source)
        self.assertEqual(self.evaluate(row, input_digest=source, legacy_federal_receipts=[original_pair])['states'], {'checked': 1})
        changed_source = digest(canonical([row['root'], root, pinned['51648c3'], DAY]))
        with self.assertRaisesRegex(ValueError, 'requires an operator-approved legacy digest pair'):
            self.evaluate(row, input_digest=changed_source, legacy_federal_receipts=[original_pair])
        fabricated = dict(row, state='partial', gaps=[{'kind': 'camara_journal_calendar', 'date': DAY, 'reason': 'unavailable'}])
        with self.assertRaisesRegex(ValueError, 'requires an operator-approved legacy digest pair'):
            self.evaluate(fabricated, input_digest=source, legacy_federal_receipts=[original_pair])
        with self.assertRaisesRegex(ValueError, 'claims a channel outside its pinned input profile'):
            self.evaluate(fabricated, input_digest=source, legacy_federal_receipts=[(source, digest(canonical(fabricated)))])

    def test_tce_monthly_and_daily_pdf_links_are_date_bound(self):
        basename = '/Home/ViewDiario/2026_10_04_Diario'

        def document_call(suffix):
            return f"onclick=\"AbreDiario('{basename}{suffix}.pdf');\""

        month = ('<input class="btn_proximo" onclick="BuscaCalendario(9, 2026);">'
                 f'<table class="tabela_calendario"><td class="diario_unico"><a {document_call("")}>4</a></td></table>')
        daily = ''.join(f'<a class="lista_diario" {document_call(suffix)}>Edição</a>' for suffix in ('', '_A'))
        for route, content, suffixes in (
            ('/Home/BuscaCalendario/?mes=10&ano=2026', month, ('',)),
            ('/Home/RetornaDiarios/?dia=4&mes=10&ano=2026', daily, ('', '_A')),
        ):
            with self.subTest(route=route):
                listing = TCE_ORIGIN + route
                row = self.portal('oversight-directory', 'https://www.tce.mg.gov.br/', listing, content.encode())
                for suffix in suffixes:
                    pdf = TCE_ORIGIN + basename + suffix + '.pdf'
                    row['editions'].append({'url': listing, 'pdf_url': pdf, 'id': digest(pdf.encode()), 'date': DAY})
                row.update(window=[DAY, DAY], archive_coverage=[{'date': DAY, 'url': listing,
                           'sha256': row['requests'][-1]['sha256'], 'edition_count': len(suffixes)}])
                self.assertEqual(self.evaluate(row)['states'], {'checked': 1})
                row['requests'][-1] = self.response(listing, row['root_url'], content.replace('2026_10_04', '2026_10_05').encode())
                with self.assertRaisesRegex(ValueError, 'PDF date differs'):
                    self.evaluate(row)

    def test_tjmg_retained_dates_are_meaningful_despite_pdf_gap(self):
        listing = TJMG_INDEX + '?mes=10&ano=2026&tipoDiario=2inst%7Cadm&lista=Pesquisar+Di%E1rios'
        html = b'<a href="javascript:retornaValores(\'04/10/2026\')">04/10/2026</a>'
        row = self.portal('mg-judiciary', 'https://www.tjmg.jus.br/portal-tjmg/', listing, html)
        coverage = {'kind': 'official_gazette_edition_calendar', 'status': 'complete', 'month': '2026-10',
                    'caderno': 'administrativo', 'url': listing, 'listing_urls': [listing], 'edition_dates': [DAY]}
        row.update(state='partial', gaps=[{'reason': 'tjmg_signed_pdf_captcha'}], archive_coverage=[coverage])
        self.assertEqual(self.evaluate(row)['states'], {'partial': 1})
        coverage['edition_dates'] = ['2026-10-05']
        with self.assertRaisesRegex(ValueError, 'dates differ from the retained listing'):
            self.evaluate(row)

    def test_legacy_portal_receipt_with_only_a_listing_gap_remains_valid(self):
        root = 'https://www.camara.leg.br/'
        row = self.portal('federal-legislative', root, root + 'concursos', b'<p>Official archive</p>')
        row.update(state='blocked', gaps=[{'reason': 'institution_range_coverage_unqualified', 'url': root}])
        self.assertEqual(self.evaluate(row)['states'], {'blocked': 1})

    def test_directory_digest_must_be_from_its_own_retained_listing(self):
        root, listing = 'https://www.gov.br/', 'https://www.gov.br/example-directory'
        row = self.portal('federal-executive', root, listing, b'<a href="/example">Example</a>')
        coverage = {'url': listing, 'sha256': row['requests'][-1]['sha256'], 'members': [{'name': 'Example'}]}
        row.update(registry_rows=1, directory_coverage=coverage)
        self.assertEqual(self.evaluate(row)['source_days'][0]['registry_rows'], 1)
        coverage['sha256'] = row['requests'][0]['sha256']
        with self.assertRaisesRegex(ValueError, 'Directory coverage does not match'):
            self.evaluate(row)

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
