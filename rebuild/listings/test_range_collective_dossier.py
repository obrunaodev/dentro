"""Replay a ministry-to-organizer chain without a known opening or authorization ID."""
from datetime import date
from pathlib import Path
import tempfile
import time
from unittest import TestCase

from rebuild.listings.date_range import observe
from rebuild.listings.range_collective_dossier import replay
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from rebuild.listings.test_collective_homologation import ALLOCATION, ANNEX, GENERAL, SCOPED
from rebuild.listings.test_daily_dou_continuation import pdf


ROOT = 'https://example.gov.br/concursos'
EVENT = 'https://banca.example.org/evento-piloto'
OPENING = EVENT + '/abertura.pdf'
PARTIAL = EVENT + '/resultado.pdf'
PROGRESS = EVENT + '/atualizacao.pdf'
PROGRESS_CAPTION = 'Edital Instituto nº 117, de 13 de junho de 2025: atualização da divulgação sub judice'
PROGRESS_TEXT = '''DIÁRIO OFICIAL DA UNIÃO
Publicado em: 15/06/2025 | Edição: 42 | Seção: 3 | Página: 15
Órgão: Instituto Federal de Teste
EDITAL INSTITUTO Nº 117, DE 13 DE JUNHO DE 2025
Bem como no Edital Instituto nº 83/2025 - Concurso Público, de 2 de março de 2025,
torna pública a atualização da relação de pessoas candidatas na condição de sub judice.
1. Este anexo contém dados de candidaturas.'''
OPENING_TEXT = '''EDITAL INSTITUTO Nº 83, DE 2 DE MARÇO DE 2025
Tendo em vista as autorizações concedidas por meio da Portaria MGI nº 279,
 de 2 de fevereiro de 2025, e Portaria MGI nº 380, de 3 de fevereiro de 2025,
 resolve divulgar a abertura das inscrições para o concurso público.
Referência: Edital Instituto nº 83/2025.
Anexo I, que contempla o Bloco Temático 1'''
PROFILE = {'adapter':'portal', 'hosts':['example.gov.br','banca.example.org'],
           'protocol':'collective-official-dossier', 'organizer_host':'banca.example.org',
           'issuer_label':'instituto', 'institution_name':'Instituto Federal de Teste',
           'institution_siorg':'https://estruturaorganizacional.dados.gov.br/id/unidade-organizacional/42'}


def listing(day, url, title):
    return (f'<div class="paragraph"><time datetime="{day}T12:00:00Z"></time>'
            f'<a href="{url}">{title}</a></div>')


def observe_pages(folder, pages, profile, through):
    def network(url, method, body, headers, allowance, deadline, **options):
        medium = 'application/pdf' if url.endswith('.pdf') else 'text/html; charset=utf-8'
        return Response(url, pages[url], 200, {'content-type':medium})

    def capture(*args, **options):
        return OfficialFetch(*args, **options, network=network)

    root = {'id':'test-collective', 'scope':'federal', 'kind':'institution_portal', 'branch':'executive'}
    return observe((root,ROOT,profile,through),(through,through),folder,{},time.monotonic()+15,
                   fetch_class=capture)


class CollectiveDossierTests(TestCase):
    def observe_progress(self, folder, *, text=PROGRESS_TEXT, enabled=True, day='2025-06-15', caption=PROGRESS_CAPTION):
        pages = {
            ROOT: f'<div><a href="{EVENT}">Área oficial da banca</a></div>'.encode(),
            EVENT: (listing('2025-03-02', OPENING, 'Edital de abertura')
                    + listing(day, PROGRESS, caption)).encode(),
            OPENING: pdf(2, OPENING_TEXT.splitlines()),
            PROGRESS: pdf(3, text.splitlines()),
        }
        profile = {**PROFILE, 'collective_progress': enabled}
        return observe_pages(folder, pages, profile, date(2025, 6, 15))

    def test_exact_progress_is_linked_without_changing_lifecycle_or_disclosing_annex_text(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            result = self.observe_progress(path)
            self.assertEqual(result['gaps'], [])
            opening, update = replay(result, path, ROOT, {**PROFILE, 'collective_progress': True})
            self.assertEqual(update['identity']['identifier'], '117')
            self.assertEqual(update['references'], [opening['identity']])
            self.assertEqual(update['facts'], {'official_progress': 'atualizacao da divulgacao sub judice'})
            self.assertIsNone(update['lifecycle'])
            self.assertEqual(result['collective_progress_version'], 1)

    def test_unretained_progress_does_not_change_legacy_replay(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            result = self.observe_progress(path, enabled=False)
            del result['collective_progress_version']
            opening, = replay(result, path, ROOT, {**PROFILE, 'collective_progress': True})
            self.assertEqual(opening['identity']['identifier'], '83')
            self.assertNotIn(PROGRESS, {row['url'] for row in result['requests']})

    def test_progress_rejects_conflicting_printed_identity_or_parent(self):
        cases = (
            ('117, DE 13', '119, DE 13', 'collective_progress_printed_identity_unverified'),
            ('15/06/2025', '16/06/2025', 'collective_progress_printed_identity_unverified'),
            ('83/2025', '99/2025', 'collective_progress_opening_or_clause_unverified'),
            ('2 de março de 2025', '3 de março de 2025', 'collective_progress_opening_or_clause_unverified'),
            ('Bem como no', 'Segundo Edital Instituto nº 99/2025 e bem como no',
             'collective_progress_opening_or_clause_unverified'),
            ('torna pública a atualização', 'menciona a atualização', 'collective_progress_opening_or_clause_unverified'),
        )
        with tempfile.TemporaryDirectory() as folder:
            for old, new, reason in cases:
                with self.subTest(new=new):
                    result = self.observe_progress(Path(folder), text=PROGRESS_TEXT.replace(old, new))
                    self.assertEqual(len(result['official_acts']), 1)
                    self.assertEqual(result['gaps'][0]['reason'], reason)

    def test_remaining_vacancies_progress_is_not_a_homologation(self):
        caption = PROGRESS_CAPTION.replace('atualização da divulgação sub judice', 'recomposição de vagas remanescentes')
        text = PROGRESS_TEXT.replace(
            'torna pública a atualização da relação de pessoas candidatas na condição de sub judice',
            'torna pública a classificação de pessoas candidatas em razão da necessidade '
            'de recomposição das vagas remanescentes')
        with tempfile.TemporaryDirectory() as folder:
            result = self.observe_progress(Path(folder), text=text, caption=caption)
        opening, update = result['official_acts']
        self.assertEqual(update['references'], [opening['identity']])
        self.assertEqual(update['facts'], {'official_progress': 'recomposicao de vagas remanescentes'})
        self.assertIsNone(update['lifecycle'])
        self.assertIsNone(result['role_homologation_report'])

    def test_same_event_progress_outside_requested_day_is_not_fetched(self):
        with tempfile.TemporaryDirectory() as folder:
            result = self.observe_progress(Path(folder), day='2025-06-14')
            self.assertEqual(len(result['official_acts']), 1)
            self.assertEqual(result['gaps'], [])
            self.assertNotIn(PROGRESS, {row['url'] for row in result['requests']})

    def observe(self, folder, *, other_opening='83/2025', partial_caption='Homologação parcial'):
        pages = {
            ROOT: f'<div><a href="{EVENT}">Área oficial da banca</a></div>'.encode(),
            EVENT: ('<div>' + listing('2025-03-02', OPENING, 'Edital de abertura')
                    + listing('2025-06-12', PARTIAL, partial_caption) + '</div>').encode(),
            OPENING: pdf(2, OPENING_TEXT.splitlines()),
            PARTIAL: pdf(3, ['EDITAL INSTITUTO Nº 110, DE 11 DE JUNHO DE 2025',
                             f'Nos termos do Edital Instituto nº {other_opening}, homologa o resultado',
                             'final dos cargos submetidos à fase 2 do concurso público.',
                             '1. Relação de cargos.']),
        }

        return observe_pages(folder,pages,PROFILE,date(2025,6,15))

    def test_exact_replay_keeps_opening_and_partial_event(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            result = self.observe(path)
            self.assertEqual(result['gaps'], [])
            opening, partial = replay(result,path,ROOT,PROFILE)
            self.assertEqual([act['identifier'] for act in opening['facts']['collective_authorizations']],
                             ['279','380'])
            self.assertIsNone(partial['lifecycle'])
            self.assertEqual(partial['references'], [opening['identity']])
            result['official_acts'][1]['lifecycle'] = 'finalized'
            with self.assertRaisesRegex(ValueError, 'acts_differ'):
                replay(result,path,ROOT,PROFILE)

    def test_same_banca_does_not_prove_a_result_for_another_edital(self):
        with tempfile.TemporaryDirectory() as folder:
            result = self.observe(Path(folder),other_opening='99/2025')
            self.assertEqual(len(result['official_acts']), 1)
            self.assertEqual(result['gaps'][0]['reason'], 'collective_scoped_result_unverified')

    def test_later_daily_windows_revisit_original_dossier_and_accumulate_role_proof(self):
        profile = {**PROFILE, 'role_homologation': True}
        partials = [
            (PARTIAL, '2026-05-02', SCOPED),
            (EVENT+'/new.pdf', '2027-07-03',
             SCOPED.replace('B1-02-\nA.', 'B1-02-B.').replace('(B1-02-A) Técnico', '(B1-02-B) Analista')),
        ]
        base = [
            ('2025-03-02', OPENING, 'Edital de abertura', OPENING_TEXT),
            ('2025-03-02', EVENT+'/vagas.pdf', 'Anexo I – Bloco Temático 1',
             ALLOCATION+'(B1-02-B) - Instituto de Pesquisa\nCargo: Analista'),
            ('2026-03-13', EVENT+'/geral.pdf', 'Resultado Definitivo da Classificação Final após a primeira confirmação: Edital',
             GENERAL.replace('87/2025','83/2025').replace('B1-02-A.', 'B1-02-A; B1-02-B.')),
            ('2026-03-13', EVENT+'/bloco.pdf', 'Bloco Temático 1: Resultado Definitivo da Classificação Final após a primeira confirmação', ANNEX),
        ]
        with tempfile.TemporaryDirectory() as folder:
            for index, day in enumerate(('2026-03-20', '2026-05-03', '2027-07-04')):
                rows = base + [(posted, url, 'Homologação parcial',
                                f'EDITAL INSTITUTO Nº {110+offset}, DE {posted[8:]} DE '
                                f'{("MAIO", "JULHO")[offset]} DE {posted[:4]}\n'+body.replace('87/2025','83/2025'))
                               for offset,(url,posted,body) in enumerate(partials[:index])]
                pages = {url:pdf(i+1,text.splitlines()) for i,(_,url,_,text) in enumerate(rows)}
                pages[ROOT] = f'<a href="{EVENT}">Área oficial da banca</a>'.encode()
                pages[EVENT] = ''.join(listing(posted,url,title) for posted,url,title,_ in rows).encode()
                path = Path(folder)
                result = observe_pages(path,pages,profile,date.fromisoformat(day))
                self.assertEqual(result['gaps'], [])
                opening, *_ = replay(result,path,ROOT,profile)
                coverage = opening['facts']['role_homologation']
                self.assertEqual((opening['identity']['identifier'], coverage['verified'], coverage['complete']),
                                 ('83', index+1, index==2))
