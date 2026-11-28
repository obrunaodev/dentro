"""Verify transactional public revisions, replay and isolation of rejected acquisitions."""
from copy import deepcopy
import os
import unittest
from uuid import uuid4

import psycopg

from rebuild.catalog.act_delivery import publish_act
from rebuild.catalog.availability_delivery import publish_availability
from rebuild.catalog.delivery_outbox import _entry
from rebuild.catalog.lifecycle_correction_sender import correction_witness
from rebuild.catalog.test_availability_wire import availability_observation
from rebuild.events.test_act_snapshots import evidence


@unittest.skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'Isolated migrated database required')
class ActDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.connection = psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True)
        self.addCleanup(self.connection.close)
        self.enterContext(self.connection.transaction(force_rollback=True))

    def test_collective_role_rechecks_advance_one_contest_and_replay_safely(self):
        from rebuild.catalog.edition_authorization_link import publish_collective
        from rebuild.listings.collective_homologation import reconcile
        from rebuild.listings.test_collective_homologation import ALLOCATION, ANNEX, GENERAL, OPENING, SCOPED
        from rebuild.core.encoding import canonical, digest

        opening = evidence(uuid4().hex, stage='edital_published')
        opening['identity']['kind'] = 'edital'
        opening['facts']['collective_authorizations'] = [evidence(uuid4().hex)['identity'] for _ in range(2)]
        allocations = ALLOCATION + '(B1-02-B) - Instituto de Pesquisa\nCargo: Analista'
        general = GENERAL.replace('B1-02-A.', 'B1-02-A; B1-02-B.')
        second = SCOPED.replace('B1-02-\nA.', 'B1-02-B.').replace('(B1-02-A) Técnico', '(B1-02-B) Analista')
        observations = []
        for scoped, count, stage in (([], 1, 'edital_published'), ([SCOPED], 2, 'edital_published'),
                                     ([SCOPED, second], 3, 'finalized')):
            audit = reconcile(OPENING, {1: allocations}, general, {1: ANNEX}, scoped)
            verified = sum(row['homologation'] is not None
                           for group in audit['organs'].values() for row in group)
            self.assertEqual(verified, count)
            observed = deepcopy(opening)
            observed['facts']['role_homologation'] = {
                'verified': verified, 'total': 3, 'complete': audit['parent_finalized'],
                'gap_count': len(audit['gaps']), 'report_digest': digest(canonical(audit)),
            }
            result = publish_collective(self.connection, observed)
            self.assertEqual(result['status'], 'queued')
            payload = _entry(self.connection, result['sequence']).message['payload']
            self.assertEqual((payload['revision'], payload['lifecycle']), (count, stage))
            self.assertEqual(payload['acts'][0]['lifecycle'], 'edital_published')
            observations.append((observed, result))
        self.assertEqual(len({result['contest_id'] for _, result in observations}), 1)
        for observed, _ in observations:
            self.assertEqual(publish_collective(self.connection, observed),
                             observations[-1][1] | {'status': 'replayed'})

    def test_organizer_reuses_a_corrected_authorization_and_deduplicates_capture(self):
        from rebuild.catalog.organizer_update import publish_organizer

        old = evidence(uuid4().hex, facts={'official_locator': {'page': '20'}, 'official_section': 'DO1'})
        slug = uuid4().hex
        old['source']['url'] = f'https://www.in.gov.br/web/dou/-/old-{slug}'
        new = deepcopy(old)
        new['published_on'] = '2026-07-02'
        new['source'].update(url=f'https://www.in.gov.br/web/dou/-/new-{slug}', document_digest='e' * 64)
        new['facts']['corrects_dou_locator'] = {'day': old['published_on'], 'section': 'DO1', 'page': '20'}
        first = publish_act(self.connection, old)
        publish_act(self.connection, new)
        item = {'authorization_urls': [old['source']['url']], 'organizer': 'Instituto Azul',
                'published_on': '2026-11-16', 'sha256': '4' * 64, 'stage': 'organizer_selected',
                'url': f'https://www.gov.br/example/noticias/seleciona-concurso-{slug}'}
        updated = publish_organizer(self.connection, item)
        self.assertEqual((updated['contest_id'], updated['revision']), (first['contest_id'], 3))
        self.assertEqual(publish_organizer(self.connection, item | {'sha256': '5' * 64}),
                         updated | {'status': 'replayed'})
        self.assertEqual(publish_organizer(self.connection, item | {'authorization_urls': ['https://www.in.gov.br/no-match']}),
                         {'status': 'pending', 'reason': 'unresolved_contest_reference'})
        envelope = _entry(self.connection, updated['sequence']).message
        self.assertEqual(envelope['payload']['acts'][-1]['facts']['organizer'],
                         {'name': 'Instituto Azul', 'stage': 'organizer_selected'})

    def test_organizer_contract_carries_only_the_proven_roles(self):
        from rebuild.catalog.organizer_update import publish_organizer

        authorization = evidence(uuid4().hex)
        authorization['source']['url'] = 'https://www.in.gov.br/web/dou/-/act-' + uuid4().hex
        first = publish_act(self.connection, authorization)
        role = {'title': 'Analista', 'vacancies': 30}
        item = {'authorization_urls': [authorization['source']['url']], 'organizer': 'Instituto Azul',
                'published_on': '2026-11-16', 'signed_on': '2026-11-15', 'sha256': '4' * 64,
                'stage': 'contract_signed', 'scope_sha256': '5' * 64,
                'scope_source_url': 'https://www.gov.br/example/concursos', 'roles': [role],
                'url': 'https://pncp.gov.br/api/pncp/v1/orgaos/12345678000100/contratos/2026/2'}
        updated = publish_organizer(self.connection, item)
        self.assertEqual((updated['contest_id'], updated['revision']), (first['contest_id'], 2))
        snapshot = _entry(self.connection, updated['sequence']).message['payload']
        self.assertEqual(snapshot['acts'][-1]['facts']['organizer']['roles'], [role])
        self.assertEqual(snapshot['acts'][0]['lifecycle'], 'authorized')
        self.assertEqual(snapshot['it_status'], 'unresolved')
        self.assertEqual(publish_organizer(self.connection, item | {'scope_sha256': '6' * 64}),
                         updated | {'status': 'replayed'})

    def test_replay_and_cited_change_share_one_id_and_two_sequences(self):
        first = evidence(uuid4().hex)
        first['facts'] = {'private_extraction_detail':'local'}
        recorded = publish_act(self.connection,first)
        replay = publish_act(self.connection,first)
        self.assertEqual((recorded['sequence'],recorded['contest_id']), (replay['sequence'],replay['contest_id']))
        opening = evidence(uuid4().hex,signed='2026-07-11',stage='edital_published',refs=[first])
        second = publish_act(self.connection,opening)
        self.assertEqual((second['contest_id'],second['revision']), (recorded['contest_id'],2))
        rows = self.connection.execute('''SELECT envelope FROM public.dentro_iaia_official_act_outbox
            WHERE contest_id=%s ORDER BY revision''',(second['contest_id'],)).fetchall()
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0][0]['payload']['acts'][0]['facts'],{})
        changed = deepcopy(first)
        changed['source']['document_digest'] = 'a'*64
        self.assertEqual(publish_act(self.connection,changed)['status'],'pending')

    def test_rollback_leaves_no_current_row_or_outbox(self):
        first = evidence(uuid4().hex)
        with self.connection.transaction(force_rollback=True):
            contest = publish_act(self.connection,first)['contest_id']
        for table in ('dentro_iaia_official_act_snapshot','dentro_iaia_official_act_outbox'):
            self.assertEqual(self.connection.execute(f'SELECT count(*) FROM public.{table} WHERE contest_id=%s',
                                                      (contest,)).fetchone(),(0,))

    def test_availability_requires_published_exact_opening_and_replays_same_lane_event(self):
        gazette = 'https://dom-web.pbh.gov.br/visualizacao/ato/135791'
        opening = evidence(uuid4().hex, stage='edital_published', facts={'official_gazette_url': gazette})
        opening['identity']['kind'] = 'edital'
        observed = availability_observation(opening)
        self.assertEqual(publish_availability(self.connection, observed)['status'], 'pending')
        accepted = publish_act(self.connection, opening)
        wrong = deepcopy(observed)
        wrong['source_identity']['official_gazette_url'] = None
        self.assertEqual(publish_availability(self.connection, wrong)['status'], 'pending')
        wrong['source_identity'].update(official_gazette_url=gazette, document_digest='3' * 64)
        self.assertEqual(publish_availability(self.connection, wrong)['status'], 'pending')
        first = publish_availability(self.connection, observed)
        replay = publish_availability(self.connection, observed)
        contest = accepted['contest_id']
        self.assertEqual(first, {'status': 'queued', 'contest_id': contest, 'sequence': accepted['sequence'] + 1})
        self.assertEqual(replay, {**first, 'status': 'replayed'})
        entry = _entry(self.connection, first['sequence'])
        self.assertEqual(entry.message['payload'], {'contest_id': contest, 'observation': observed})
        recapture = deepcopy(observed)
        recapture.update(proof_id='d'*64)
        recapture['observation_source']['document_digest'] = 'f'*64
        self.assertEqual(publish_availability(self.connection,recapture),replay)
        newer = availability_observation(opening,day='2026-11-07')
        self.assertEqual(publish_availability(self.connection,newer)['sequence'],first['sequence']+1)

    def test_detached_correction_reproduces_immutable_prior_and_replacement_snapshots(self):
        old = evidence(uuid4().hex, facts={'official_locator': {'page': '20'}, 'official_section': 'DO1'})
        old['source']['url'] = 'https://www.in.gov.br/web/dou/-/old-12345'
        new = deepcopy(old)
        new['published_on'] = '2026-07-02'
        new['source'].update(url='https://www.in.gov.br/web/dou/-/new-23456', document_digest='e' * 64)
        new['facts']['corrects_dou_locator'] = {'day': old['published_on'], 'section': 'DO1', 'page': '20'}
        first = publish_act(self.connection, old)
        second = publish_act(self.connection, new)
        original = _entry(self.connection, first['sequence']).message
        message = _entry(self.connection, second['sequence']).message
        self.assertIsNone(correction_witness(self.connection, original))
        witness = correction_witness(self.connection, message)
        self.assertEqual((witness['previous_payload_digest'], witness['after_document']),
                         (original['payload_digest'], new['source']['document_digest']))
        self.assertEqual(_entry(self.connection, second['sequence']).message, message)

    def test_correction_lookup_leaves_non_autocommit_connection_idle(self):
        from psycopg.pq import TransactionStatus
        from rebuild.delivery.contract import ContractError

        with psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN']) as connection:
            wanted = {'schema_version': '2.5.0', 'payload': {'contest_id': str(uuid4()), 'revision': 2}}
            with self.assertRaisesRegex(ContractError, 'adjacent approved'):
                correction_witness(connection, wanted)
            self.assertEqual(connection.info.transaction_status, TransactionStatus.IDLE)
