"""Replay a ministry-to-organizer chain without a known opening or authorization ID."""
from datetime import date
from pathlib import Path
import tempfile
import time
from unittest import TestCase

from rebuild.listings.date_range import observe
from rebuild.listings.range_collective_dossier import replay
from rebuild.listings.range_http import OfficialFetch, Response
from rebuild.listings.test_collective_homologation import ALLOCATION, ANNEX, GENERAL, SCOPED
from rebuild.listings.test_daily_dou_continuation import pdf


ROOT = 'https://example.gov.br/concursos'
EVENT = 'https://banca.example.org/evento-piloto'
OPENING = EVENT + '/abertura.pdf'
PARTIAL = EVENT + '/resultado.pdf'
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
