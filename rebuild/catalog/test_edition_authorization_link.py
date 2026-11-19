"""Prove exact DOU fulfillment and keep split or unverified allocations unresolved."""

from copy import deepcopy
from datetime import date
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from rebuild.blind.handoff_html import normalized
from rebuild.catalog.act_delivery import publish_act
from rebuild.catalog.edition_authorization_link import bind_citation, derive
from rebuild.catalog.edition_catalog import enqueue
from rebuild.institutions.source import canonical, digest
from rebuild.listings.daily_dou_literal import literal_proof
from rebuild.listings.dossier_queue import edition_digest
from rebuild.listings.dossier_replay import replay
from rebuild.listings.daily_dou_page_scope import tokens
from rebuild.listings.daily_local_openings import authorization_proof

DSN = os.environ.get('DENTRO_TEST_EDITION_AUTHORIZATION_DSN')
ISSUER = 'Instituto de Serviços Federais'
SIGNED = '2025-07-08'
CITATION = 'em cumprimento à autorização concedida pela Portaria/MGI nº 1.234, de 7 de maio de 2025'
FULL = CITATION + ', para o provimento da totalidade dos cargos autorizados'
OTHER = ('em cumprimento à autorização concedida pelo Decreto da Secretaria de Serviços'
         ' nº 73/2025, de 7 de maio de 2025, para o provimento da totalidade dos cargos autorizados')


def prove(literal, page, *, role):
    assert literal and page == 1 and not role
    return {'page': 1, 'start': 10, 'stop': 10 + len(literal.split()), 'page_digest': 'e' * 64}


class AuthorizationCitationTests(TestCase):
    def test_accepts_exact_worded_scope_only_when_native_proof_verifies(self):
        result = derive('Torna público o edital, ' + FULL, prove)
        self.assertEqual((result['status'], result['identity']['identifier'], result['identity']['signed_on']),
                         ('verified', '1234', '2025-05-07'))
        self.assertIn('totalidade dos cargos autorizados', result['literal'])

        def unverified(*args, **kwargs):
            raise ValueError('Original page differs')

        self.assertEqual(derive(FULL, unverified)['reason'], 'authorization_reference_unverified')

    def test_collective_preamble_retains_all_exact_identities_but_requires_reconciliation(self):
        text = ('Tendo em vista as autorizações concedidas por meio da Portaria MGI nº 1.234, de 7 de maio de 2025, '
                'e Portaria MGI nº 1.365, de 14 de maio de 2025, e o disposto no Decreto nº 13.002, '
                'de 1 de abril de 2025, resolve divulgar a abertura das inscrições deste concurso público.')
        link = derive(text, prove)
        self.assertEqual(link['reason'], 'collective_authorization_requires_reconciliation')
        self.assertEqual([act['identifier'] for act in link['identities']], ['1234', '1365'])
        self.assertNotIn('decreto', link['literal'])
        for invalid in (text.replace('1.365', '1.234').replace('14 de maio', '7 de maio'),
                        text.replace('resolve divulgar a abertura das inscrições', 'homologa o resultado'),
                        text.replace('1.365, de 14 de maio de 2025', '1.365')):
            self.assertNotIn('identities', derive(invalid, prove) or {})

    def test_link_can_use_original_printed_word_scope(self):
        text = ('A autoridade aprova os requisitos gerais e torna pública a realização do concurso. '
                + FULL + ', comunica a abertura das inscrições nas datas fixadas no calendário do edital.')
        words = [{'text': word, 'bbox': (index * 10, 0, index * 10 + 8, 10)}
                 for index, word in enumerate(text.split())]
        page = {'page': 1, 'printed_page': 49, 'sha256': 'f' * 64, 'scope': {'start': 0, 'stop': len(words),
                'article_start': 0, 'article_stop': len(tokens(text))}}
        captured = {'article_text': text, 'manifest': {'pages': [page]}, 'native_words': [words]}
        outcome = derive(text, lambda literal, page, role: literal_proof(captured, literal, page=page))
        self.assertEqual(outcome['status'], 'verified')
        self.assertEqual(outcome['proof']['printed_page'], 49)

    def test_does_not_link_a_split_citation_or_unsupported_scope(self):
        for text in (CITATION, CITATION + ', para o provimento de parte dos cargos autorizados',
                     FULL + ' em etapa parcial', 'Publicação parcial, ' + FULL, FULL + ' em 1/2 das vagas',
                     CITATION + ', que autorizou o provimento da totalidade dos cargos autorizados'):
            with self.subTest(text=text):
                self.assertEqual(derive(text, prove)['reason'], 'authorization_allocation_unresolved')
        self.assertEqual(derive(FULL + '. Além disso, ' + CITATION, prove)['reason'],
                         'multiple_opening_authorizations')
        self.assertIsNone(derive('Aplica-se a Portaria MGI nº 3, de 3 de julho de 2023.', prove))
        self.assertEqual(derive('Tendo em vista a autorização prevista na Portaria MGI nº 1.234.', prove)['reason'],
                         'authorization_reference_unverified')

    def test_preserves_the_cited_kind_and_serial_fraction_for_an_unfamiliar_issuer(self):
        self.assertEqual(derive(OTHER, prove)['citation'],
                         {'kind': 'decreto', 'identifier': '73/2025', 'signed_on': '2025-05-07',
                          'issuer': 'secretaria de servicos'})

    def test_local_issuer_citation_binds_native_words_on_its_physical_page(self):
        printed = 'A abertura é publicada ' + OTHER + '.'
        captured = {'owned_pages': {5: (printed, 0, len(printed))}}
        link = derive(printed, lambda literal, page, role: authorization_proof(captured, literal, page=page),
                      citation_page=5)
        self.assertEqual((link['status'], link['proof']['page'], link['proof']['word_start']), ('unbound', 5, 4))


@skipUnless(DSN, 'Set DENTRO_TEST_EDITION_AUTHORIZATION_DSN to an isolated iaia database')
class OpeningAuthorizationRuntimeTests(TestCase):
    def setUp(self):
        self.connection = psycopg.connect(DSN, autocommit=True)
        self.addCleanup(self.connection.close)
        transaction = self.connection.transaction(force_rollback=True)
        transaction.__enter__()
        self.addCleanup(transaction.__exit__, None, None, None)
        self.link = derive(FULL, prove)
        for function, response in (('issuer', (ISSUER, 'a' * 64)), ('_legacy', (None, None, None))):
            replacement = patch('rebuild.catalog.edition_catalog.' + function, return_value=response)
            replacement.start()
            self.addCleanup(replacement.stop)

    def seed_authorization(self, *, beneficiary=ISSUER, identity=None, beneficiary_id='institution:' + '6' * 64,
                           level='federal', official_issuer=None):
        facts = {'it_status': 'eligible', 'workplace_ufs': ['31']}
        if official_issuer is not None:
            facts['official_issuer'] = official_issuer
        return publish_act(self.connection, {
            'identity': identity if identity is not None else self.link['identity'],
            'references': [], 'lifecycle': 'authorized',
            'beneficiary': {'institution_id': beneficiary_id, 'name': beneficiary, 'level': level,
                            'power': None, 'jurisdiction_uf': None, 'jurisdiction_city': None},
            'published_on': '2025-05-07',
            'source': {'url': 'https://www.in.gov.br/web/dou/-/portaria-1234-716754425',
                       'document_digest': '1' * 64, 'proof_id': '2' * 64},
            'facts': facts,
        })

    def work(self, link, number=42):
        review = {'issuer_id': 'institution:' + '8' * 64, 'issuer_scope': 'federal-services',
                  'opening': {'literal': f'EDITAL {number}/2025'},
                  'declaration': {'literal': 'Torna pública a realização do Concurso Público.'}}
        opening = {'page': 1, 'start': 10, 'stop': 14, 'page_digest': 'b' * 64}
        role = {'page': 2, 'start': 64, 'stop': 70, 'page_digest': 'c' * 64}
        decision = {'number': number, 'edition_year': 2025, 'signed_on': SIGNED, 'review_digest': '9' * 64,
                    'role': {'code': 8, 'title': 'Analista', 'area': 'Informática', 'specialty': None},
                    'proofs': {'opening': opening, 'offering': role}}
        approval = {'authority': [ISSUER, 'a' * 64], 'review': review, 'decision': deepcopy(decision)}
        if link is not None:
            decision['authorization_link'] = link
        date_value = '2025-07-09'
        candidate = {'publisher_kind': 'diario_oficial_da_uniao', 'publication_id': '591277541',
                     'date': date_value, 'gazette_url': 'https://www.in.gov.br/web/dou/-/edital-591277541'}
        manifest = {'capture': {'page_count': 2}, 'document_digest': '3' * 64, 'retrieved_at': '2025-07-09T08:00:00Z'}
        checkpoint = {'state': 'checked'}
        receipt, run_id, candidate_id = digest(canonical(checkpoint)), digest(uuid4().bytes), digest(uuid4().bytes)
        token = uuid4()
        self.connection.execute("""INSERT INTO public.dentro_iaia_date_range_checkpoint
          (run_id,root_id,publication_day,attempt,input_digest,receipt_digest,payload)
          VALUES (%s,'dou',%s,1,%s,%s,%s)""", (run_id, date_value, '7' * 64, receipt, Jsonb(checkpoint)))
        self.connection.execute("""INSERT INTO public.dentro_iaia_daily_edition_intake
          (candidate_id,source_kind,publication_day,run_id,root_id,checkpoint_attempt,receipt_digest,candidate,
           state,manifest,approval,lease,leased_until)
          VALUES (%s,'dou',%s,%s,'dou',1,%s,%s,'approved',%s,%s,%s,clock_timestamp()+interval '5 minutes')""",
          (candidate_id, date_value, run_id, receipt, Jsonb(candidate), Jsonb(manifest), Jsonb(approval), token))
        return {'id': candidate_id, 'token': token, 'source': 'dou', 'state': 'approved', 'attempt': 1,
                'day': date.fromisoformat(date_value), 'run': run_id, 'root': 'dou', 'receipt': receipt,
                'candidate': candidate, 'manifest': manifest, 'approval': approval}, decision

    def test_verified_opening_queues_same_contest_and_blocks_second_allocation(self):
        first = self.seed_authorization()
        work, decision = self.work(self.link)
        opened = enqueue(self.connection, work, decision)
        self.assertEqual((opened['state'], opened['contest_id'], opened['sequence']),
                         ('queued', first['contest_id'], first['sequence'] + 2))
        payload, = self.connection.execute("""SELECT envelope->'payload'
            FROM public.dentro_iaia_official_act_outbox WHERE contest_id=%s AND revision=2""",
            (first['contest_id'],)).fetchone()
        self.assertEqual((payload['lifecycle'], payload['it_status'], payload['workplace_ufs']),
                         ('edital_published', 'unresolved', None))
        self.assertEqual(payload['acts'][1]['references'], [self.link['identity']])
        queued = self.connection.execute('''SELECT generation,act_revision,candidate_id,edition_digest
            FROM public.dentro_iaia_dossier_queue WHERE contest_id=%s''', (first['contest_id'],)).fetchone()
        self.assertEqual(queued,(3,2,work['id'],edition_digest(work)))
        other, other_decision = self.work(self.link, number=43)
        self.assertEqual(enqueue(self.connection, other, other_decision)['issue'],
                         'authorization_multiple_opening_allocations')

    def test_collective_opening_has_one_parent_and_rejects_competing_opening(self):
        members = [self.link['identity'], {**self.link['identity'], 'identifier': '987'}]
        link = {'status': 'held', 'reason': 'collective_authorization_requires_reconciliation',
                'proof': self.link['proof'], 'literal': self.link['literal'], 'identities': members}

        def approved(number):
            work, decision = self.work(link, number=number)
            work['approval']['decision'] = decision
            self.connection.execute('''UPDATE dentro_iaia_daily_edition_intake SET approval=%s
                WHERE candidate_id=%s''', (Jsonb(work['approval']), work['id']))
            return work, decision

        unsigned, unapproved_decision = self.work(link)
        with self.assertRaisesRegex(ValueError, 'retained original proof'):
            enqueue(self.connection, unsigned, unapproved_decision)
        work, decision = approved(42)
        outcome = enqueue(self.connection, work, decision)
        self.assertEqual(outcome['state'], 'queued')
        payload, = self.connection.execute('''SELECT envelope->'payload' FROM dentro_iaia_official_act_outbox
            WHERE contest_id=%s''', (outcome['contest_id'],)).fetchone()
        self.assertEqual(payload['acts'][0]['facts']['collective_authorizations'], members)
        self.assertEqual(enqueue(self.connection, *approved(42))['contest_id'], outcome['contest_id'])
        self.assertEqual(enqueue(self.connection, *approved(43))['issue'],
                         'collective_authorization_conflicting_opening')

    def test_absent_authorization_defers_while_mismatched_beneficiary_stays_held(self):
        work, decision = self.work(self.link)
        self.assertEqual(enqueue(self.connection, work, decision)['state'], 'deferred')
        self.seed_authorization(beneficiary='Instituição diferente')
        work, decision = self.work(self.link)
        self.assertEqual(enqueue(self.connection, work, decision)['issue'], 'authorization_beneficiary_unverified')

    def test_no_explicit_reference_uses_existing_opening_publication(self):
        first = self.seed_authorization()
        work, decision = self.work(None)
        opened = enqueue(self.connection, work, decision)
        self.assertEqual(opened['state'], 'queued')
        self.assertNotEqual(opened['contest_id'], first['contest_id'])

    def test_replays_committed_full_edition_using_its_signed_canonical_id(self):
        work, decision = self.work(None)
        opened = enqueue(self.connection,work,decision)
        contest = opened['contest_id']
        for table in ('evidence_generation','queue'):
            self.connection.execute(f'DELETE FROM public.dentro_iaia_dossier_{table} WHERE contest_id=%s',(contest,))
        self.connection.execute('''INSERT INTO public.dentro_iaia_dossier_replay_cursor (kind,after_key)
            VALUES ('edition',%s) ON CONFLICT (kind) DO UPDATE SET after_key=excluded.after_key''',
            (str(opened['sequence']-1),))
        self.assertEqual(replay(self.connection,limit=1)['edition'],{'examined':1,'eligible':1})
        self.assertEqual(replay(self.connection,limit=1)['edition'],{'examined':0,'eligible':0})
        queued = self.connection.execute('''SELECT generation,act_revision,candidate_id,edition_digest
            FROM public.dentro_iaia_dossier_queue WHERE contest_id=%s''', (contest,)).fetchone()
        self.assertEqual(queued,(1,None,work['id'],edition_digest(work)))

    def test_resolves_external_authority_only_with_exact_beneficiary_and_unique_issuer(self):
        link = derive(OTHER, prove)
        opening_issuer = 'institution:' + '8' * 64
        for department, beneficiary in (('Norte', opening_issuer), ('Sul', 'institution:' + '4' * 64),
                                        ('Leste', opening_issuer)):
            hierarchy = f'Governo Estadual {department}/Secretaria de Serviços'
            authority = 'institution:' + digest(canonical(['dou-issuer-v1', normalized(hierarchy)]))
            identity = {**{key: link['citation'][key] for key in ('kind', 'identifier', 'signed_on')},
                        'issuer_id': authority}
            result = self.seed_authorization(identity=identity, beneficiary_id=beneficiary, level='state',
                                             official_issuer=hierarchy)
            if department == 'Norte':
                first = result['contest_id']
                expected = identity
            bound, issue = bind_citation(self.connection, link, opening_issuer)
            if department != 'Leste':
                self.assertEqual((bound['identity'], issue), (expected, None))
            else:
                self.assertEqual((bound, issue), (None, 'authorization_reference_ambiguous'))
        self.assertIsNotNone(first)

    def test_links_same_issuer_without_guessing_from_its_name_or_other_serials(self):
        unlabelled = OTHER.replace(' da Secretaria de Serviços', '')
        link = derive(unlabelled, prove)
        issuer = 'institution:' + '8' * 64
        identity = {'issuer_id': issuer, 'kind': 'decreto', 'identifier': '73/2025', 'signed_on': '2025-05-07'}
        exact = self.seed_authorization(identity=identity, beneficiary_id=issuer, level='state')
        self.seed_authorization(identity={**identity, 'identifier': '74/2025'}, beneficiary_id=issuer, level='state')
        work, decision = self.work(link)
        opened = enqueue(self.connection, work, decision)
        self.assertEqual((opened['state'], opened['contest_id']), ('queued', exact['contest_id']))
