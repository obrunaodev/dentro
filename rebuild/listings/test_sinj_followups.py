"""Exercise provenance and explicit parent requirements for regional notices."""

from unittest import TestCase

from rebuild.catalog.sinj_followup_delivery import _matches
from rebuild.listings.sinj_followups import _NOTICE, _notice


class FollowupTests(TestCase):
    def test_exact_notice_and_parent(self):
        proof = {'date': '2026-11-18', 'edition_url': 'https://publisher.example.gov.br/edition',
                 'edition_sha256': 'a' * 64}
        heading = _NOTICE.fullmatch('edital nº 123/2026, de 17 de novembro de 2026')
        body = ('resultado provisorio no concurso publico da policia militar do distrito federal\n'
                'edital de abertura nº 03/2025, de 31 de janeiro de 2025')
        notice = _notice(heading, body, proof, 68)
        self.assertEqual((notice['identifier'], notice['opening_number'], notice['opening_signed_on']),
                         ('123/2026', '3/2025', '2025-01-31'))
        territory = {'level': 'state', 'power': 'executive', 'jurisdiction_uf': '53', 'jurisdiction_city': None}
        snapshot = {'beneficiary': {**territory, 'name': 'Polícia Militar do Distrito Federal'},
                    'acts': [{'identity': {'kind': 'edital', 'identifier': '03/2025',
                                          'signed_on': '2025-01-31'}, 'lifecycle': 'edital_published',
                              'facts': {}, 'source': {'url': 'https://publisher.example.gov.br/opening'}}]}
        self.assertTrue(_matches(snapshot, notice, territory))
        self.assertFalse(_matches(snapshot, {**notice, 'opening_signed_on': '2025-01-30'}, territory))
        self.assertFalse(_matches(snapshot, {**notice, 'opening_context': 'policia civil'}, territory))
        self.assertIsNone(_notice(heading, body + '\nedital de abertura nº 4, de 31 de janeiro de 2025', proof, 68))
        self.assertIsNone(_notice(heading, body.replace('de abertura', 'de retificação'), proof, 68))


class FollowupDeliveryTests(TestCase):
    def test_postgres_holds_without_parent_then_replays_once(self):
        import os
        from uuid import uuid4

        import psycopg

        from rebuild.catalog.sinj_followup_delivery import deliver
        from rebuild.events.test_act_snapshots import evidence

        dsn = os.getenv('DENTRO_TEST_OFFICIAL_ACT_DSN')
        if not dsn:
            self.skipTest('Isolated migrated PostgreSQL required')
        scope = {'level': 'state', 'power': 'executive', 'jurisdiction_uf': '53', 'jurisdiction_city': None}
        name = 'Authority ' + uuid4().hex
        notice = dict(identifier='123/2026', signed_on='2026-11-17', published_on='2026-11-18',
                      opening_number='3/2025', opening_signed_on='2025-01-30',
                      opening_context=name.lower(), edition_url='https://publisher.example.gov.br/issue',
                      edition_sha256='a' * 64, proof_id='b' * 64)
        with psycopg.connect(dsn, autocommit=True) as db:
            self.assertEqual(deliver(db, notice, scope)['status'], 'held')
            act = evidence(uuid4().hex, stage='edital_published')
            act['identity'].update(kind='edital', identifier='03/2025', signed_on='2025-01-30')
            act['beneficiary'].update(**scope, name=name)
            bad = {**act, 'beneficiary': {**act['beneficiary'], 'name': 'Unrelated employer'}}
            self.assertEqual(deliver(db, notice, scope, recovered=bad)['reason'], 'recovered_opening_not_bound')
            first = deliver(db, notice, scope, recovered=act)
            contest = first['contest_id']
            second = deliver(db, notice, scope, recovered=act)
            self.assertEqual((first['status'], second['status']), ('queued', 'replayed'))
            self.assertEqual(first['contest_id'], contest)
            self.assertEqual(first['sequence'], second['sequence'])
            snapshot, = db.execute("""SELECT snapshot FROM dentro_iaia_official_act_snapshot
                WHERE contest_id=%s ORDER BY revision DESC LIMIT 1""", (contest,)).fetchone()
            self.assertEqual(snapshot['lifecycle'], 'edital_published')
            self.assertEqual(len(snapshot['acts']), 2)


class ParentRecoveryTests(TestCase):
    def test_employer_scope_excludes_subunit_and_ambiguity(self):
        from rebuild.listings.sinj_parent_opening import _employer

        context = 'departamento de gestao da autoridade publica do distrito'
        employer = 'AUTORIDADE PÚBLICA DO DISTRITO'
        subunit = 'DEPARTAMENTO DE GESTÃO'
        self.assertEqual(_employer(employer + '\n' + subunit, context), employer)
        self.assertIsNone(_employer(employer + '\nOUTRA AUTORIDADE', context + ' e outra autoridade'))

    def test_old_or_terminal_notice_does_not_start_backtracking(self):
        from datetime import date
        from rebuild.listings.sinj_parent_opening import recover

        notice = {'opening_signed_on': '2025-01-31', 'published_on': '2026-11-18',
                  'opening_context': 'homologacao do resultado final'}
        self.assertIsNone(recover(notice, {}, date(2026, 11, 23), self.fail))
        self.assertIsNone(recover({**notice, 'opening_context': 'convocacao'}, {}, date(2026, 12, 20), self.fail))
