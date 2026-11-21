"""Exercise campus changes, reaffirmations and scope preservation across amendments."""

from unittest import TestCase

from rebuild.listings.dossier_campus import resolve_campus


def _campus(name):
    return f'2.11. Lotação: as vagas oferecidas neste Edital serão lotadas no Instituto Público, no Campus {name}.'


class CampusDossierTests(TestCase):
    def setUp(self):
        self.opening = ['2.1. As atribuições do cargo de Professor de Educação Superior são as estabelecidas em lei.',
                        _campus('Campus Antigo')]
        self.first = ('1ª retificação', ['II – Fica alterada a lotação das vagas. Onde se lê: ' +
                                        _campus('Campus Antigo') + ' Leia-se: ' + _campus('Campus Novo')])
        self.second = ('2ª retificação', ['I – Permanecem integralmente inalterados o Anexo I – Quadro Geral de Vagas, '
                                          'inclusive a lotação no Campus Campus Novo.'])
        self.third = ('3ª retificação', ['I – Fica alterado o prazo de inscrições.\n'
                                          'II – Permanecem inalteradas as demais disposições.'])

    def test_ordered_chain_carries_named_role_to_the_new_city(self):
        self.assertEqual(resolve_campus(self.opening, [self.first, self.second, self.third]),
                         ('Professor de Educação Superior', 'campus novo'))

    def test_chain_holds_missing_revision_or_conflicting_previous_city(self):
        with self.assertRaisesRegex(ValueError, 'sequence'):
            resolve_campus(self.opening, [self.first, self.third])
        with self.assertRaisesRegex(ValueError, 'previous operative'):
            resolve_campus(self.opening, [(self.first[0], [self.first[1][0].replace('Campus Antigo','Outro')])])
        self.assertIsNone(resolve_campus(self.opening[1:], []))

    def test_checked_department_dispatch_retains_the_role(self):
        from rebuild.listings.dossier_campus import resolve_department_places

        self.assertEqual(resolve_department_places(self.opening, [self.first, self.second], 'MG'),
                         ('Professor de Educação Superior', ['campus novo']))

    def test_daily_selects_a_held_department_before_an_unprocessed_directory(self):
        import os
        from uuid import UUID

        dsn = os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN')
        if not dsn:
            self.skipTest('isolated PostgreSQL test DSN is required')
        import psycopg

        from rebuild.catalog.act_delivery import publish_act
        from rebuild.catalog.test_availability_wire import opening_snapshot
        from rebuild.listings.dossier_department_chain import _due

        with psycopg.connect(dsn, autocommit=True) as db, db.transaction(force_rollback=True):
            first = UUID('10000000-0000-4000-8000-000000000001')
            second = UUID('10000000-0000-4000-8000-000000000002')
            for position, contest in enumerate((first, second), 1):
                opening = opening_snapshot()['acts'][0]
                opening['identity']['identifier'] = str(position)
                opening['facts']['department_index_url'] = 'https://example.gov.br/department/'
                publish_act(db, opening, contest_id=contest)
            db.execute("""INSERT INTO dentro_iaia_signed_dossier_daily(contest_id,generation,state)
                VALUES (%s,1,'held')""", (second,))
            self.assertEqual(_due(db), (second,))
            db.execute("""UPDATE dentro_iaia_department_chain_recheck
                SET next_attempt=now()+interval '1 day' WHERE contest_id=%s""", (second,))
            self.assertEqual(_due(db), (first,))
            self.assertEqual(db.execute('SELECT count(*) FROM dentro_iaia_department_chain_recheck').fetchone(),
                             (2,))

    def test_issuer_supplements_stay_scoped_to_the_selected_department_profile(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from rebuild.listings.range_http import issuer_contexts

        with TemporaryDirectory() as directory:
            path = Path(directory) / 'issuers.json'
            path.write_text('{"unrelated.gov.br":{"file":"unused.der"}}')
            self.assertEqual(issuer_contexts(path, {'example.gov.br'}, selected_only=True), {})
            with self.assertRaisesRegex(ValueError, 'configured source hosts'):
                issuer_contexts(path, {'example.gov.br'})

    def test_numbered_department_heading_binds_generic_declaration(self):
        from rebuild.listings.range_department_amendments import _signing_date

        profile = dict(government_heading='Governo do Estado', name='Universidade Estadual Exemplo',
                       heading_alias='UEE')
        page = ('Governo do Estado\nEdital de Concurso Público da Universidade Estadual Exemplo – UEE\n'
                'Departamento de História\nEDITAL Nº 05/2026 – 2ª RETIFICAÇÃO\n'
                'A Reitoria torna pública a retificação do Edital nº 05/2026.\n'
                'Reitoria da Universidade Estadual Exemplo – UEE, em Cidade/MG, aos 3 de maio de 2026.')
        self.assertEqual(_signing_date([page], profile, 'departamento de historia', '5', '2026', '2', 2),
                         '2026-05-03')
        with self.assertRaisesRegex(ValueError, 'identity_unverified'):
            _signing_date([page], profile, 'departamento de historia', '5', '2026', '3', 2)
