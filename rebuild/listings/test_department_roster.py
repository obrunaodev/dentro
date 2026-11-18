"""Exercise date-independent membership, amendment scope and the official specialty column."""
from datetime import date
import json
import tempfile
from pathlib import Path
from unittest import TestCase, skipUnless
from uuid import uuid4
import os

from rebuild.blind.handoff_trust import canonical_url
from rebuild.listings.faculty_opening_areas import opening_areas, opening_status
from rebuild.listings.range_department_roster import _amendment_preserves_areas, _member_notice, roster_members
from rebuild.listings.range_http import Response, SourceFailure


def html(path, text):
    return Response('https://concurso.universidade.edu.br/' + path, text.encode(), 200,
                    {'content-type': 'text/html; charset=utf-8'})


class DepartmentRosterTests(TestCase):
    def test_url_preserves_escapes_and_encodes_unicode_once(self):
        url = canonical_url('https://edital.gov.br/Nº–1%2FAnexo.pdf?campo[]=á+1')
        self.assertEqual(url, 'https://edital.gov.br/N%C2%BA%E2%80%931%2FAnexo.pdf?campo[]=%C3%A1+1')
        self.assertEqual(canonical_url(url), url)
        with self.assertRaises(ValueError):
            canonical_url('https://edital.gov.br/a/%252e%252e/b')

    def test_current_membership_is_independent_of_registration_and_main_heading(self):
        directory = html('concursos/', '<h2>Concursos em andamento</h2>'
                         '<a href="/area/">Departamento de Estudos</a><a href="/area/">Departamento de Estudos</a>')
        name, = roster_members(directory)
        content = ('<h2>Departamento de Estudos Sociais</h2><a href="/edital.pdf">'
                   'Edital 84 – Departamento de Estudos – Publicado em 3 de julho de 2025</a>')
        detail = html('area/', content + '<a href="/inscr.pdf">Homologação das inscrições do Edital 84/2025</a>')
        self.assertEqual(_member_notice(detail, name, date(2025, 11, 18))[:2], ('84', '2025'))
        with self.assertRaisesRegex(SourceFailure, 'closure'):
            _member_notice(html('area/',content + '<a href="/fim.pdf">Homologação do resultado final do Edital 84/2025</a>'),
                           name, date(2025, 11, 18))
        with self.assertRaisesRegex(SourceFailure, 'identity'):
            _member_notice(detail, 'departamento de engenharia', date(2025, 11, 18))
        with self.assertRaisesRegex(SourceFailure, 'ambiguous'):
            _member_notice(html('area/',content + content.partition('</h2>')[2].replace('84', '102').replace('/edital.pdf', '/old.pdf')),
                           name, date(2025, 11, 18))

    def test_untrusted_other_host_and_duplicate_member_labels_are_rejected(self):
        for url in ('https://portal.example.org/info', '/different/'):
            with self.subTest(url=url), self.assertRaises((SourceFailure, ValueError)):
                roster_members(html('roster', '<h2>Concursos em andamento</h2><a href="/area/">Departamento de Letras</a>'
                                    f'<a href="{url}">Departamento de Letras</a>'))

    def test_closed_section_and_html_terminal_notice_never_imply_current_membership(self):
        page = html('roster', '<h2>Concursos em andamento</h2><a href="/a/">Departamento A</a>'
                    '<h2>Concursos encerrados</h2><a href="/b/">Departamento B</a>')
        self.assertEqual(list(roster_members(page)), ['departamento a'])
        detail = html('a', '<h2>Departamento A</h2><a href="/original.pdf">'
                      'Edital 18 – Departamento A – Publicado em 4 de maio de 2025</a>'
                      '<a href="/resultado-oficial/">Homologação do resultado final do edital 18/2025</a>')
        with self.assertRaisesRegex(SourceFailure, 'closure'):
            _member_notice(detail, 'departamento a', date(2025, 7, 1))

    def test_degree_or_unbalanced_row_cannot_confirm_it(self):
        def sample(area, degree, totals='2   0   0   2'):
            return ['ANEXO I – QUADRO GERAL DE VAGAS\nCódigo Grande Área/Área de Conhecimento\n'
                    f' 01   {area:39} IV - Mestre    {degree:27}  {totals}\nObservações:\n']
        positive = opening_areas(sample('EXATAS/CIÊNCIA DA COMPUTAÇÃO','Ciência da Computação'))
        self.assertEqual((opening_status(positive), positive[0]['code']), ('eligible', 1))
        self.assertNotEqual(opening_status(opening_areas(sample('HUMANAS/FILOSOFIA','Ciência da Computação'))), 'eligible')
        self.assertFalse(opening_areas(sample('EXATAS/INFORMÁTICA','Computação','2   0   0   9')))
        bad = sample('SAÚDE/MEDICINA','Medicina')[0].replace('Observações:', '02 EXATAS/COMPUTAÇÃO   IV - Mestre   1 0 0 1\nObservações:')
        self.assertEqual(opening_areas([bad]), [])

    def test_exam_location_disclosure_can_use_any_unchanged_publisher_host(self):
        from rebuild.listings.faculty_opening_areas import exam_date_change
        heading = 'no item 3, das disposicoes preliminares, subitem 3.4, fica alterada a data de realizacao da prova.'
        paragraph = ('3.4. a prova de conhecimentos sera realizada no dia 01/02/2025, '
                     'em local e horario a serem divulgados por ato proprio no sitio oficial do concurso '
                     'https://concursos.exemplo.edu.br.')
        moved = paragraph.replace('01/02/2025', '02/02/2025')
        self.assertTrue(exam_date_change(heading, paragraph, moved))
        self.assertFalse(exam_date_change(heading, paragraph, moved.replace('exemplo.', 'outra.')))
        self.assertFalse(exam_date_change(heading, paragraph, moved + ' ficam excluidas as vagas.'))

    def test_amendment_must_preserve_the_actual_it_role(self):
        head = 'Retificação do Edital nº 18/2025\n'
        for clause, valid in (
            ('I – No item 1, fica alterada a data de realização da prova.', True),
            ('II – No Anexo I, ficam alteradas a formação acadêmica e habilitação mínima para as vagas do código 03.', True),
            ('II – No Anexo I, ficam alteradas a formação acadêmica e habilitação mínima para as vagas do código 02.', False),
            ('I – No item 1, na data de realização serão excluídas as vagas referidas.', False),
            ('I – No item 1, data de realização da prova. Fica suprimida a única vaga de Computação.', False),
            ('I – No item 1, Data de realização da prova. Fica sem efeito a vaga de Ciência da Computação.', False),
            ('I – No item 1, Data de realização da prova. As vagas passam a ser exclusivamente de Filosofia.', False),
            ('I – No item 1, fica alterada a data de realização da prova. Filosofia passa a ser a única opção.', False),
            ('I – No item 4, Período de inscrições. Fica sem efeito a vaga de Computação.', False),
            ('I – No item 6, Reserva de vagas. As vagas passam a ser exclusivamente de Filosofia.', False),
            ('I – Permanecem inalteradas as demais disposições. As vagas passam a ser de Filosofia.', False),
            ('I – Permanecem inalteradas as demais disposições. Onde se lê: requisitos atuais. '
             'Leia-se: as vagas passam a ser de Filosofia.', False),
            ('I – No Anexo I, ficam alteradas a formação acadêmica e habilitação mínima para as vagas do código 03. '
             'As vagas do código 02 passam a ser de Filosofia.', False),
            ('I – No item 1, data de realização da prova. Onde se lê: Ciência da Computação. Leia-se: Filosofia.', False),
            ('I – No item 1, fica alterada a área de conhecimento.', False),
            ('I – Fica estabelecida nova tabela de vagas.', False),
        ):
            with self.subTest(clause=clause):
                self.assertEqual(_amendment_preserves_areas([head+clause], '18','2025',{2}),valid)
        self.assertFalse(_amendment_preserves_areas([head+'I – Permanecem inalteradas as demais disposições.'], '19','2025',{2}))

    def test_exam_schedule_pins_both_paragraphs_to_the_declared_subitem(self):
        title = 'EDITAL Nº 18/2025 – 1ª RETIFICAÇÃO'
        introduction = ('I – No item 9, Dos Procedimentos do Concurso, subitem 9.2, '
                        'Fica alterada a data de realização da Prova de Conhecimentos, nos seguintes termos:')
        old = ('9.2. A Prova de Conhecimentos será realizada no dia 12/06/2025, em local e horário a serem '
               'divulgados por ato próprio no sítio oficial do Concurso https://concurso.unimontes.br.')
        prior = f'{title}\n{introduction}\nONDE SE LÊ:\n{old}\n{title} - Página 1 de 2'
        changed = old.replace('12/06/2025', '20/06/2025')
        for replacement, valid in ((changed, True), (changed.replace('9.2.', '9.3.'), False),
                                   (changed + ' As vagas passam a ser exclusivamente de Filosofia.', False)):
            with self.subTest(replacement=replacement):
                revised = f'{title}\nLEIA-SE:\n{replacement}\n{title} - Página 2 de 2'
                self.assertEqual(_amendment_preserves_areas([prior, revised], '18', '2025', {2}), valid)

    def test_genuine_procedural_families_reject_an_appended_vacancy_change(self):
        # Complete clause extracts from the four published 01/2026 amendments, including the reserve appendices.
        path = Path(__file__).with_name('fixtures') / 'faculty-amendment-scope.json'
        clauses = json.loads(path.read_bytes())
        title = 'Retificação do Edital nº 01/2026\nI – '
        for family, clause in clauses.items():
            with self.subTest(family=family):
                self.assertTrue(_amendment_preserves_areas([title + clause], '1', '2026', {1, 2}))
                for added in ('Fica sem efeito a vaga de Ciência da Computação.',
                              'As vagas passam a ser exclusivamente de Filosofia.',
                              'Filosofia passa a ser a única opção.'):
                    for separator in (' ', '\n'):
                        amended = title + clause + separator + added
                        self.assertFalse(_amendment_preserves_areas([amended], '1', '2026', {1, 2}), added)
        for family, boundary in (('preserved_quotas_and_appendices', '10.2.1.'), ('reserve_addition', '6.23.')):
            with self.subTest(family=family):
                inserted = clauses[family].replace(boundary, 'Filosofia passa a ser a única opção. ' + boundary, 1)
                self.assertNotEqual(inserted, clauses[family])
                self.assertFalse(_amendment_preserves_areas([title + inserted], '1', '2026', {1, 2}))

    def test_partial_fee_and_appeal_prefixes_cannot_assert_preservation(self):
        title = 'Retificação do Edital nº 01/2026\nI – '
        changed = ' Fica sem efeito a vaga de Ciência da Computação.'
        for prefix in ('Fica assegurado o direito de isenção aos candidatos.',
                       'Para fins de aplicação do prazo de impugnação, ficam ratificadas as disposições do edital.'):
            with self.subTest(prefix=prefix):
                self.assertFalse(_amendment_preserves_areas([title + prefix + changed], '1', '2026', {1, 2}))


@skipUnless(os.environ.get('DATABASE_DSN'), 'isolated PostgreSQL required')
class BlindDirectoryTests(TestCase):
    def test_roots_only_run_cannot_consume_prior_catalog_anchors_or_reuse_assisted_receipt(self):
        from rebuild.listings.date_range import run, run_identity
        from rebuild.listings.runner import connect
        root = {'id': 'fixture-public-directory'}
        profile = {'adapter': 'portal', 'active_index_family': 'pbh', 'hosts': ['institution.gov.br']}
        roots = [(root, 'https://institution.gov.br/', profile)]
        window = date(2025, 3, 10), date(2025, 3, 10)
        observation = 'blind-' + uuid4().hex
        seen = []
        def inspect(task, *_args, **kwargs):
            seen.append(kwargs)
            return {'state': 'checked','gaps': []}
        with tempfile.TemporaryDirectory() as tmp, connect() as db:
            report = run(db, roots, window, observation, Path(tmp), max_tasks=1, seconds=12, observer=inspect, blind=True)
            self.assertEqual(seen, [{}])
            self.assertNotEqual(report['run_id'], run_identity(roots, window, observation))
            repeated = run(db, roots, window, observation, Path(tmp), max_tasks=1, seconds=12, observer=inspect, blind=True)
            self.assertEqual(repeated['new_checkpoints'], 0)
