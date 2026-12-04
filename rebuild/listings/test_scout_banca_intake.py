"""Verify that organizer links resolve exactly one signed opening."""
from datetime import date, datetime, timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from uuid import uuid4
from zoneinfo import ZoneInfo

import psycopg

from rebuild.catalog.act_delivery import publish_act
from rebuild.events.test_act_snapshots import evidence
from rebuild.core.encoding import digest
from rebuild.transport.http import Response
from rebuild.listings.scout_banca_intake import advance, bind_referral


@skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'Isolated migrated PostgreSQL required')
class ScoutBancaIntakeTests(TestCase):
    def test_exact_openings_separate_concurso_routes_and_replay(self):
        scope = 'municipal:executive:35:3550308'
        with psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True) as db:
            ids = set()
            for body in (b'Opening A', b'Opening B'):
                key = uuid4().hex
                edital = f'https://publisher.example.gov.br/{key}.pdf'
                event = f'https://organizer.example.org/{key}'
                referral = {'edital_url': edital, 'candidate': event, 'status': 'evidence_ready',
                            'official_chain': [{'url': edital, 'sha256': digest(body)}],
                            'edital_sha256': digest(body)}

                def fetch(url, deadline):
                    return Response(url, body, 200, {})

                self.assertEqual(bind_referral(db, scope, date.today(), referral, fetch)['reason'],
                                 'opening_not_bound')
                act = evidence(key, stage='edital_published')
                act['identity']['kind'] = 'edital'
                act['beneficiary'].update(level='municipal', power='executive',
                                          jurisdiction_uf='35', jurisdiction_city='3550308')
                act['source'].update(url=edital, document_digest=digest(body))
                contest = publish_act(db, act)['contest_id']
                ids.add(contest)
                self.assertEqual(bind_referral(db, 'municipal:executive:35:3509502', date.today(),
                                               referral, fetch)['reason'], 'opening_scope_or_identity_changed')
                for _ in range(2):
                    self.assertEqual(bind_referral(db, scope, date.today(), referral, fetch),
                                     {'status': 'linked', 'contest_id': contest})
                saved = db.execute("""SELECT evidence->>'contest_id'
                    FROM dentro_iaia_official_source_history WHERE scope=%s AND url=%s""",
                                   (scope, event)).fetchall()
                self.assertEqual(saved, [(contest,)])
            self.assertEqual(len(ids), 2)


    def test_empty_receipts_leave_daily_intake_idle(self):
        with psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True) as db:
            self.assertIsNone(advance(db, 'public.dentro_iaia_deepseek_scout', None,
                                      self.fail, self.fail))


    def test_retained_edital_is_used_without_refetching_dynamic_html(self):
        body = b'<p>Opening</p>'
        checksum = digest(body)
        referral = {'edital_url': 'https://publisher.example.gov.br/test',
                    'candidate': 'https://organizer.example.org/event', 'status': 'evidence_ready',
                    'official_chain': [{'sha256': checksum}], 'edital_sha256': checksum}
        with psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True) as db, TemporaryDirectory() as tmp:
            work = Path(tmp)
            path = work / checksum
            path.write_bytes(body)
            self.assertEqual(bind_referral(db, 'municipal:executive:35:3550308', date.today(),
                                           referral, self.fail, work=work)['reason'], 'opening_not_bound')
            path.write_bytes(b'changed')
            self.assertEqual(bind_referral(db, 'municipal:executive:35:3550308', date.today(),
                                           referral, self.fail, work=work)['reason'], 'opening_source_changed')

    def test_daily_recheck_only_reuses_signed_opening_for_monitor_request_ids(self):
        scope = 'municipal:executive:35:3550308'
        key = uuid4().hex
        edital = f'https://publisher.example.gov.br/{key}'
        event = f'https://organizer.example.org/{key}'
        raw = (b'<html><script src="/ruxitagentjs_abcd.js" '
               b'data-dtconfig="rid=RID_10|rpid=-12|domain=example.gov.br"></script>'
               b'<p>Opening: 10 positions</p></html>')
        fresh = raw.replace(b'RID_10', b'RID_15').replace(b'-12', b'17')
        with psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True) as db, TemporaryDirectory() as tmp:
            work = Path(tmp)
            act = evidence(key, stage='edital_published')
            act['identity']['kind'] = 'edital'
            act['beneficiary'].update(level='municipal', power='executive',
                                      jurisdiction_uf='35', jurisdiction_city='3550308')
            act['source'].update(url=edital, document_digest=digest(raw))
            contest = publish_act(db, act)['contest_id']

            def bind(body, candidate):
                checksum = digest(body)
                (work / checksum).write_bytes(body)
                ref = {'edital_url': edital, 'candidate': candidate, 'status': 'evidence_ready',
                       'official_chain': [{'sha256': checksum}], 'edital_sha256': checksum}
                return bind_referral(db, scope, date.today(), ref, self.fail, work=work)

            self.assertEqual(bind(raw, event), {'status': 'linked', 'contest_id': contest})
            self.assertEqual(bind(fresh, event), {'status': 'linked', 'contest_id': contest})
            self.assertEqual(bind(fresh, event + '-unrelated')['reason'], 'opening_not_bound')
            self.assertEqual(bind(fresh.replace(b'10 positions', b'11 positions'), event)['reason'],
                             'opening_not_bound')
            self.assertEqual(bind(fresh.replace(b'example.gov.br', b'different.gov.br'), event)['reason'],
                             'opening_not_bound')
            self.assertEqual(db.execute('SELECT count(*) FROM dentro_iaia_official_source_history WHERE url=%s',
                                        (event,)).fetchone(), (1,))

    def test_unattended_intake_admits_once_with_current_original_and_trusted_root(self):
        from psycopg.types.json import Jsonb

        scope = 'state:executive:53:-'
        root = 'https://issuer.example.gov.br/concursos'
        edital = root + '/original'
        organizer = 'https://organizer.example.org/' + uuid4().hex
        # advance() admits against the Brasília day; the container's UTC date runs a day ahead after 21:00 there.
        today = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
        stamped = today.strftime('%d/%m/%Y')
        start = (today + timedelta(days=1)).strftime('%d/%m/%Y')
        end = (today + timedelta(days=20)).strftime('%d/%m/%Y')
        raw = ('<title>Portal Documental - 90453212 - Edital de Concurso Público</title>'
               f'<p>Documento: 90453212 Publicação: {stamped} SECRETARIA DE SERVIÇOS Teste</p>'
               '<h1>EDITAL DE ABERTURA DE INSCRIÇÕES Nº 14/2026</h1>'
               '<p>Concurso público sob a responsabilidade da Fundação Exemplo.</p>'
               f'<p>Inscrições serão realizadas de {start} a {end}.</p>'
               f'<p>Em {stamped}, às 10:12. Código verificador 90453212 e o código CRC 1234ABCD.</p>').encode('latin1')
        checksum = digest(raw)
        ref = {'edital_url': edital, 'candidate': organizer, 'status': 'evidence_ready',
               'official_chain': [{'url': root, 'sha256': 'f' * 64}], 'edital_sha256': checksum}
        with psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True) as db, TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / checksum).write_bytes(raw)
            self.assertEqual(bind_referral(db, scope, today, ref, self.fail,
                                           work=work, reference=root)['reason'],
                             'opening_publisher_not_registered')
            db.execute("""INSERT INTO dentro_iaia_official_source_history
                (scope,kind,route_key,evidence_sha256,observed_on,url,evidence)
                VALUES (%s,'orgao','opening-regression',%s,CURRENT_DATE,%s,'{}')""",
                (scope, 'a' * 64, root))
            table = 'pg_temp.opening_scout_receipt'
            db.execute("""CREATE TEMP TABLE opening_scout_receipt
                (scope text, kind text, day date, reference_url text, outcome jsonb)""")
            db.execute(f"INSERT INTO {table} VALUES (%s,'banca',CURRENT_DATE,%s,%s)",
                       (scope, root, Jsonb(ref)))
            result = advance(db, table, work, lambda url, path: ref, self.fail)
            binding, = result['bindings']
            self.assertEqual(binding['status'], 'linked')
            contest = binding['contest_id']
            db.execute(f"""UPDATE {table} SET outcome=(outcome-'catalog_checked_on')
                || %s""", (Jsonb({'catalog_bindings': [{'status': 'held'}]}),))
            replay = advance(db, table, work, lambda url, path: ref, self.fail)
            self.assertEqual(replay['bindings'], result['bindings'])
            self.assertEqual(db.execute('SELECT count(*) FROM dentro_iaia_official_act_outbox WHERE contest_id=%s',
                                        (contest,)).fetchone(), (2,))
            self.assertEqual(db.execute('SELECT count(*) FROM dentro_iaia_official_source_history WHERE url=%s',
                                        (organizer,)).fetchone(), (1,))
