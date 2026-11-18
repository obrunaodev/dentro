"""Verify counted publication-date browsing independently of subject terms."""
from datetime import date
from pathlib import Path
import re
import time
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from rebuild.listings.range_court_dates import (_buckets, _corroborated_imprint, _items, _official_dates, _readable_ocr,
                                               _recover_missing_pages, _scan_scope)
from rebuild.listings.range_http import Response, SourceFailure


ROOT = 'https://repositorio.trt0.jus.br/arquivo/handle/123/7'
INDEX = ROOT + '/browse'
BASE = INDEX + '?type=dataPublicacao'
QUERY = BASE + '&order=ASC&rpp=100'
DAY = date(2025, 7, 15)
TABLE_ID = 'aspect_artifactbrowser_ConfigurableBrowse_table_browse-by-dataPublicacao-results'
FORM_ID = 'aspect_artifactbrowser_ConfigurableBrowse_div_browse-controls'
ASSIGNMENT = ('Tribunal Regional do Trabalho. Autorizar a convocação da Juíza Rita Almeida, titular da Vara do Trabalho, '
              'para substituir o Desembargador em exercício no colegiado durante os períodos de 08.10 e 12.10. '
              'A substituição temporária observará o regimento interno e seguirá a agenda das sessões ordinárias.')


def _tsv(text, confidence):
    header = 'level page_num block_num par_num line_num word_num left top width height conf text'.replace(' ', '\t')
    rows = [f'5\t1\t1\t1\t1\t{i}\t0\t0\t1\t1\t{confidence}\t{word}' for i, word in enumerate(text.split(), 1)]
    return '\n'.join([header, *rows]).encode()


def html(url, text):
    return Response(url,text.encode(),200,{'content-type':'text/html; charset=utf-8'})


def directory():
    return html(ROOT,f'<a href="{BASE}">Data de publicação</a>')


def controls():
    return html(BASE, f'<form id="{FORM_ID}" action="browse"><select name="rpp"><option value="100">100</option></select></form>')


def index_page(url, start, end, count, rows, more=''):
    body = ''.join(f'<tr><td><a href="browse?value={k}&amp;type=dataPublicacao">{k}</a></td></tr>' for k in rows)
    tail = f'<a class="next-page-link" href="{more}">Próxima página</a>' if more else ''
    return html(url,f'<p class="pagination-info">Exibindo itens {start}-{end} de {count}</p>'
                    f'<table id="{TABLE_ID}" class="ds-table"><tr><th>Data de publicação</th></tr>{body}</table>'+tail)


class CourtDateInventoryTests(TestCase):
    def test_needs_readable_text_from_each_missing_native_page(self):
        native = [ASSIGNMENT, '', '\n']
        calls = []

        def run(command, deadline, limit, *, serial_omp=False):
            self.assertTrue(deadline <= outer)
            if command[0] == '/pdfinfo':
                return b'Pages: 3\n', b''
            self.assertTrue(serial_omp)
            if command[0] == '/pdftoppm':
                calls.append(int(command[command.index('-f') + 1]))
                self.assertEqual(Path(command[-2]).read_bytes(), b'%PDF-\n%%EOF')
                return b'', b''
            self.assertEqual(command[-1], 'tsv')
            return _tsv(ASSIGNMENT, 92), b''

        outer = time.monotonic() + 2
        with patch('rebuild.listings.range_court_dates.shutil.which', side_effect=lambda name: '/' + name), \
                patch('rebuild.listings.range_court_dates._run', side_effect=run), \
                patch('rebuild.native.adapter._run', side_effect=run):
            pages, recovered = _recover_missing_pages(b'%PDF-\n%%EOF', native, outer)
            self.assertEqual((pages, recovered, calls), ([ASSIGNMENT] * 3, [2, 3], [2, 3]))
        for raw in (_tsv(ASSIGNMENT, 69), _tsv('Assinatura digital', 99)):
            with self.assertRaisesRegex(SourceFailure, 'ocr_readability_unverified'):
                _readable_ocr(raw)

    def test_unknown_or_recruitment_text_cannot_clear_an_undated_document(self):
        def scope(second, label='201-07-16', disclosed='2012-07-15', window=(DAY, DAY)):
            return _scan_scope([ASSIGNMENT, second], 'Resolução Administrativa', label, disclosed, window)
        self.assertEqual(scope(ASSIGNMENT), ('corroborated_month_day_outside_window', []))
        for second in ('II – Convocar os candidatos aprovados para posse nos cargos de Analista Judiciário.',
                       'II – Constituir comissão organizadora para o preenchimento de vagas e formação de cadastro de reserva.'):
            self.assertEqual(scope(ASSIGNMENT + second), ('unresolved_scanned_publication', [2]))
        for options in ({'label':'201-07-15'}, {'label':'199-07-16'}, {'disclosed':'2012-07-32'},
                        {'window':(DAY,date(2025,7,16))}, {'window':(date(2024,12,25),date(2025,12,24))}):
            self.assertEqual(scope(ASSIGNMENT, **options), ('unresolved_scanned_publication', []))

    def test_publication_imprint_requires_explicit_unique_corroborated_date(self):
        date_parts = re.fullmatch(r'\d+-(\d+)-(\d+)', '201-10-23')
        printed = 'Publicado no Diário do Estado do dia 23 de outubro de 2015.'
        self.assertEqual(_corroborated_imprint(printed,'2015-10-12',date_parts),'2015-10-23')
        for bad in (printed.replace('Publicado','Assinado'), printed.replace('23 de','24 de'),
                    printed + printed.replace('2015','2016')):
            self.assertIsNone(_corroborated_imprint(bad,'2015-10-12',date_parts))
        self.assertEqual(_official_dates('2004-01-23; 24/01/2004'), {date(2004,1,23), date(2004,1,24)})
        self.assertEqual(_official_dates('2004-01-23; 204-01-24'), set())

    def test_full_date_dictionary_scans_undated_buckets_and_uses_only_listed_links(self):
        further = BASE + '&offset=2'
        pages = {BASE:controls(), QUERY:index_page(QUERY,1,2,4,['sem-data','14-07-2025'],further),
                 further:index_page(further,3,4,4,['2025-07-15','2025-07-16'])}
        fetched = []
        def fetch(url, *, parent):
            fetched.append((parent,url)); return pages[url]
        receipt = {'listing_urls':[]}
        selected = _buckets(directory(),fetch,(DAY,DAY),receipt)
        self.assertEqual([(r[2],r[3]) for r in selected],[('sem-data',None),('2025-07-15',DAY)])
        self.assertEqual((receipt['date_values'],fetched[-1]),(4,(QUERY,further)))
        for _, url, label, _ in selected:
            self.assertEqual(parse_qs(urlsplit(url).query)['value'],[label])

    def test_gap_if_truncated_repeated_outside_collection_or_changed_total(self):
        tail = BASE + '&offset=1'
        for bad in (index_page(tail,2,2,3,['2025-07-15']),index_page(tail,2,2,2,['2025-07-14']),
                    index_page(tail,2,2,2,[])):
            pages={BASE:controls(),QUERY:index_page(QUERY,1,1,2,['2025-07-14'],tail),tail:bad}
            with self.assertRaises(SourceFailure):
                _buckets(directory(),lambda u,**_:pages[u],(DAY,DAY),{'listing_urls':[]})
        outside='https://other.jus.br/browse?offset=1'
        pages={BASE:controls(),QUERY:index_page(QUERY,1,1,2,['2025-07-14'],outside)}
        with self.assertRaisesRegex(SourceFailure, 'pagination'):
            _buckets(directory(),lambda u,**_:pages[u],(DAY,DAY),{'listing_urls':[]})

    def test_item_rows_are_owned_by_exact_date_and_collection(self):
        url=BASE+'&value=2025-07-15'
        content=('<h1>Visualizar Atos Administrativos pela Data de publicação "2025-07-15"</h1>'
                 '<p class="pagination-info">Exibindo itens 1-1 de 1</p>'
                 '<ul class="ds-artifact-list"><li class="ds-artifact-item"><div class="artifact-title">'
                 '<a href="/arquivo/handle/123/99">Título: Ato de 10 de julho</a></div></li></ul>')
        bucket=QUERY,url,'2025-07-15',DAY
        for markup,valid in ((content,True),(content.replace('/123/99','/909/99'),False),(content.replace('15"', '14"'),False)):
            action=lambda:list(_items(lambda u,**_:html(u,markup),bucket,directory(),{'listing_urls':[]}))
            if valid:
                row,=action();self.assertEqual(row[1:4],('Ato de 10 de julho','https://repositorio.trt0.jus.br/arquivo/handle/123/99',DAY))
            else:
                with self.assertRaises(SourceFailure):action()
