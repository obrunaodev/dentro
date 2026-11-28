"""Verify full single-career authority and a separately dated registration decision."""

from datetime import datetime
import unittest

from rebuild.catalog.edition_authorization_link import authorization_issue, derive
from rebuild.catalog.edition_full_allocation import derive_allocation
from rebuild.catalog.legacy_edition_evidence import _event_url, _stage


_TITLES = ('Cargo 1: Auditor de Serviços (ADS) - Especialidade: Auditoria',
           'Cargo 2: Auditor de Serviços (ADS) - Especialidade: Tecnologia da Informação - Ciência de Dados')
_ROLE = {'code': 2, 'title': 'Auditor de Serviços'}
_TABLE = '\n'.join(('4.1 As vagas estão distribuídas conforme o quadro a seguir:',
                    'Cargo/especialidade Lotação Vagas imediatas Limite de aprovados no concurso, incluídas as vagas imediatas',
                    'AC PcD PP PI PQ TOTAL AC PcD PP PI PQ TOTAL',
                    _TITLES[0] + ' Unidade Regional - AC 1 * 1 * * 2 1 1 1 1 1 5',
                    _TITLES[1] + ' Órgão Central - DF 2 * 1 * * 3 1 1 1 1 1 5', 'Legendas:'))
_OPENING = '\n'.join(('Edital nº 3, de 2 de outubro de 2026',
                      'Tendo em vista a autorização por meio da Portaria MGI nº 1.234, de 5 de maio de 2026, o órgão torna público o concurso.',
                      '2 Dos cargos', '2.1.1 ' + _TITLES[0], '2.1.2 ' + _TITLES[1],
                      '3 Dos requisitos para a investidura', _TABLE))


class LegacyEditionTests(unittest.TestCase):
    def test_city_names_come_from_the_exact_vacancy_rows(self):
        opening = _OPENING.replace('Unidade Regional - AC', 'Unidade Regional - Rio Branco/AC')
        opening = opening.replace('Órgão Central - DF', 'Órgão Central - Brasília/DF')
        result = derive_allocation(opening, _ROLE)
        self.assertEqual(result['workplace_names'], [{'uf':'53', 'name':'brasilia'}])
        self.assertEqual(result['workplace_ufs'], ['53'])
        self.assertNotIn('workplace_names', derive_allocation(_OPENING, _ROLE))

    def test_counts_whole_scope_and_keeps_selected_it_offering_in_its_own_territory(self):
        result = derive_allocation(_OPENING, _ROLE)
        self.assertEqual((result['title'], result['vacancies']), ('auditor de servicos', 5))
        self.assertEqual((result['it_status'], result['workplace_ufs']), ('eligible', ['53']))
        self.assertIsNone(derive_allocation(_OPENING.replace('2 * 1 * * 3', '2 * 1 * * 4'), _ROLE))
        self.assertIsNone(derive_allocation(_OPENING.replace(_TITLES[0] + ' Unidade Regional', 'Unidade Regional'), _ROLE))
        other = derive_allocation(_OPENING, {**_ROLE, 'code': 1})
        self.assertEqual((other['it_status'], other['workplace_ufs']), ('unresolved', ['12']))
        missing = derive_allocation(_OPENING.replace('Órgão Central - DF ', ''), _ROLE)
        self.assertIsNone(missing['workplace_ufs'])

    def test_exact_reference_holds_when_beneficiary_role_or_vacancies_disagree(self):
        link = derive(_OPENING, lambda *_args, **_kwargs: {'page': 1}, reviewed_role=_ROLE)
        self.assertEqual(link['status'], 'verified')
        work = {'candidate': {'date': '2026-10-03'}}
        decision = {'signed_on': '2026-10-02', 'authorization_link': link}
        authority = {'identity': link['identity'], 'lifecycle': 'authorized', 'published_on': '2026-05-06',
                     'beneficiary': {'name': 'Instituto Federal de Serviços (IFS)'},
                     'facts': {'authorized_roles': [{'title': 'Auditor de Serviços', 'vacancies': 5}]}}
        self.assertIsNone(authorization_issue(work, decision, 'Instituto Federal de Serviços', authority))
        self.assertEqual(authorization_issue(work, decision, 'Outro Órgão', authority), 'authorization_beneficiary_unverified')
        authority['facts']['authorized_roles'][0]['vacancies'] = 6
        self.assertEqual(authorization_issue(work, decision, 'Instituto Federal de Serviços', authority),
                         'authorization_allocation_unresolved')

    def test_registration_proves_current_status_with_organizer_flag_and_local_cutoff(self):
        event = {'eventoStatus': 'Abertura', 'isInscricaoAberta': False,
                 'periodoInscricao': 'De 10/10/2026 até 04/11/2026 às 18:00, horário oficial de Brasília/DF'}
        self.assertEqual(_stage(event, datetime.fromisoformat('2026-11-04T21:01:00+00:00'), '2026-10-09'),
                         'registration_closed')
        with self.assertRaises(ValueError):
            _stage(event, datetime.fromisoformat('2026-11-04T20:59:00+00:00'), '2026-10-09')
        with self.assertRaises(ValueError):
            _stage({**event, 'isInscricaoAberta': True}, datetime.fromisoformat('2026-11-04T21:01:00+00:00'),
                   '2026-10-09')
        self.assertTrue(_event_url('Executado pelo Centro Brasileiro de Pesquisa. '
                                  'http://www.cebraspe.org.br/concursos/ORG_EXEMPLO_26').endswith('/ORG_EXEMPLO_26'))


class SettlementOrderTests(unittest.TestCase):
    def setUp(self):
        import os
        import psycopg

        dsn = os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN')
        if not dsn:
            self.skipTest('Isolated migrated iaia database required')
        self.connection = psycopg.connect(dsn, autocommit=True)
        self.addCleanup(self.connection.close)
        self.enterContext(self.connection.transaction(force_rollback=True))

    def test_authorization_waits_without_allocating_then_uses_existing_opening_id(self):
        from unittest.mock import patch
        from uuid import uuid4
        from rebuild.events.test_act_snapshots import evidence
        from rebuild.catalog.edition_catalog import reconcile_authorization

        opening_id = str(uuid4())
        authorization = evidence(uuid4().hex, facts={'authorized_roles': [{'title': 'Auditor de Serviços', 'vacancies': 5}]})
        opening = evidence(uuid4().hex, signed='2026-10-02', stage='registration_closed', refs=[authorization],
                           facts={'it_status': 'eligible', 'workplace_ufs': ['53']})
        with patch('rebuild.catalog.edition_catalog.ready_recovery', return_value=None), \
             patch('rebuild.catalog.edition_catalog.pending_legacy_reference', return_value=True):
            self.assertEqual(reconcile_authorization(self.connection, authorization)['reason'],
                             'authorization_legacy_opening_pending')
            self.assertIsNone(self.connection.execute('''SELECT 1 FROM public.dentro_iaia_official_act_contest
                WHERE identity->>'identifier'=%s''', (authorization['identity']['identifier'],)).fetchone())

        prepared = {'contest_id': opening_id, 'opening': opening}
        with patch('rebuild.catalog.edition_catalog.ready_recovery', return_value=prepared), \
             patch('rebuild.catalog.edition_catalog.opening_from_recovery', return_value=(None, opening)):
            for _ in range(2):
                with self.connection.transaction(force_rollback=True):
                    result = reconcile_authorization(self.connection, authorization)
                    self.assertEqual((result['contest_id'], result['revision']), (opening_id, 2))
                    self.assertEqual(reconcile_authorization(self.connection, authorization),
                                     {**result, 'status': 'replayed'})

    def test_retrieves_current_exact_authorization_scope(self):
        from copy import deepcopy
        from uuid import uuid4
        from rebuild.events.test_act_snapshots import evidence
        from rebuild.catalog.act_delivery import publish_act
        from rebuild.catalog.edition_authorization_link import authorization_locked

        first = evidence(uuid4().hex, facts={'authorized_roles': [{'title': 'Auditor de Serviços', 'vacancies': 5}]})
        later = deepcopy(first)
        later['facts']['authorized_roles'][0]['vacancies'] = 7
        original = publish_act(self.connection, first)
        updated = publish_act(self.connection, later)
        self.assertEqual((updated['contest_id'], updated['revision']), (original['contest_id'], 2))
        _, stored, _ = authorization_locked(self.connection, first['identity'])
        self.assertEqual(stored['facts']['authorized_roles'][0]['vacancies'], 7)

    def test_validates_scope_that_survives_tentative_publication(self):
        from copy import deepcopy
        from unittest.mock import patch
        from uuid import uuid4
        from rebuild.events.test_act_snapshots import evidence
        from rebuild.catalog.act_delivery import publish_act
        from rebuild.catalog.edition_authorization_link import authorization_locked
        from rebuild.catalog.edition_catalog import reconcile_authorization

        initial = evidence(uuid4().hex)
        original = publish_act(self.connection, initial)
        contest = original['contest_id']
        enriched = deepcopy(initial)
        enriched['facts']['authorized_roles'] = [{'title': 'Auditor de Serviços', 'vacancies': 5}]
        changed = deepcopy(enriched)
        changed['facts']['authorized_roles'][0]['vacancies'] = 7
        opening = evidence(uuid4().hex, signed='2026-10-02', stage='registration_closed', refs=[initial])

        def prove(_prepared, latest):
            decision = {'signed_on': opening['identity']['signed_on'],
                        'authorization_link': {'identity': latest['identity'],
                                               'allocation': {'title': 'auditor de servicos', 'vacancies': 5}}}
            issue = authorization_issue({'candidate': {'date': opening['published_on']}}, decision,
                                        latest['beneficiary']['name'], latest)
            return issue, opening

        with patch('rebuild.catalog.edition_catalog.ready_recovery', return_value={'contest_id': contest}), \
             patch('rebuild.catalog.edition_catalog.opening_from_recovery', side_effect=prove):
            result = reconcile_authorization(self.connection, enriched)
            self.assertEqual((result['contest_id'], result['revision']), (contest, 3))
            self.assertEqual(reconcile_authorization(self.connection, changed)['reason'],
                             'authorization_allocation_unresolved')
        _, current, _ = authorization_locked(self.connection, initial['identity'])
        self.assertEqual(current['facts']['authorized_roles'][0]['vacancies'], 5)


class RecoverySpoolTests(unittest.TestCase):
    def test_idle_worker_seeds_under_writable_artifact_mount(self):
        from pathlib import Path
        from unittest.mock import patch
        from rebuild.listings.daily_edition import run_one

        with patch('rebuild.listings.daily_edition._discovery', return_value=None) as discovery, \
             patch('rebuild.listings.daily_edition.store.claim', return_value=None), \
             patch('rebuild.listings.daily_edition.seed_legacy_opening', return_value=None) as recovery:
            connection = object()
            self.assertEqual(run_one(connection, Path('/evidence'), Path('/artifacts'), object())['state'], 'idle')
            discovery.assert_called_once_with(connection, Path('/evidence/bodies'))
            recovery.assert_called_once_with(connection, Path('/artifacts/legacy-editions'))

    def test_legacy_spool_replays_exact_listing_and_keeps_prior_spool_compatibility(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from rebuild.core.encoding import digest
        from rebuild.listings.daily_edition import _dou_candidates, _verified_dou_listing
        from rebuild.listings.range_dou import _Page, _reader, _read_section
        from rebuild.listings.range_http import Response
        from rebuild.listings.test_range_dou import DAY, ROUTES, listing, publication
        from rebuild.listings.test_range_dou_pages import URL

        listed = {**publication('DO3', 'edital-1234', '77'), 'artType': 'Edital de Concurso Público'}
        raw = (ROUTES.split('<script id="params"', 1)[0] + listing('DO3', {'DO1E': False}, [listed])).encode()
        reply = Response(URL, raw, 200, {'content-type': 'text/html'})
        reader = _reader(_Page(raw), URL, ())
        _, _, rows = _read_section(reader, DAY, 'DO3', URL, None, lambda *_args, **_kwargs: reply)
        receipt = {'url': URL, 'method': 'GET', 'status': 200, 'sha256': digest(raw)}
        payload = {'day': DAY.isoformat(), 'publications': rows, 'requests': [receipt], 'gaps': []}
        work = {'day': DAY, 'candidate': next(_dou_candidates(payload))}
        with TemporaryDirectory() as folder:
            normal = Path(folder)/'evidence'/'bodies'
            legacy = Path(folder)/'artifacts'/'legacy-editions'/'bodies'
            normal.mkdir(parents=True)
            legacy.mkdir(parents=True)
            original = normal/receipt['sha256']
            repair = legacy/receipt['sha256']
            repair.write_bytes(raw)
            self.assertEqual(_verified_dou_listing(work, payload, (normal, legacy)), legacy)
            original.write_bytes(raw)
            self.assertEqual(_verified_dou_listing(work, payload, (normal, legacy)), normal)
            original.write_bytes(b'wrong')
            repair.write_bytes(b'wrong')
            with self.assertRaisesRegex(ValueError, 'could not be verified'):
                _verified_dou_listing(work, payload, (normal, legacy))
