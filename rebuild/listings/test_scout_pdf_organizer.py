"""Exercise signed municipal PDF referrals, table evidence and unattended registry binding."""

from datetime import date
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

import psycopg

from rebuild.catalog.act_delivery import publish_act
from rebuild.events.test_act_snapshots import evidence
from rebuild.institutions.source import digest
from rebuild.listings import deepseek_scout, scout_signed_organizer
from rebuild.listings.range_http import Response
from rebuild.listings.scout_banca_intake import bind_referral
from rebuild.listings.scout_consolidated_edital import compare_table_version, compare_visible_changes, same_amendment
from rebuild.listings.scout_pdf_organizer import _event, executor
from rebuild.listings.test_municipal_archive_referrals import pdf


ROOT = 'https://www.fundacaoexemplo.org.br/'
TITLE = 'Concurso Público da Câmara Municipal de Exemplo - SC'
CLAUSE = ('1.1 O Concurso Público será executado pela Fundação Exemplo, CNPJ: 12.345.678/0001-90, '
          'endereço eletrônico www.fundacaoexemplo.org.br.')
BENEFICIARY = dict(name='Câmara de Vereadores de Exemplo', power='legislative', jurisdiction_uf='42')
HEADER = 'CARGO HORAS EXTRA'
BEFORE = HEADER + ' Tesoureiro 10 10 Contador 10 10'
AFTER = HEADER + ' Tesoureiro 12 10 Contador 10 10'
MARK = ' Alteração oriunda da retificação n.º 02.'
TABLE = 'TABELA 4.8 '


class SignedPdfTests(TestCase):
    def test_executor_and_website_belong_to_one_affirmative_appointment(self):
        self.assertEqual(executor([CLAUSE]), dict(name='Fundação Exemplo',cnpj='12.345.678/0001-90',page=1,root_url=ROOT))
        for text in (CLAUSE.replace('será', 'não será'), CLAUSE.replace('O Concurso', 'Se o Concurso'),
                     CLAUSE.replace('1.1 ', 'Revoga a alegação de que\n'), CLAUSE.replace('será', 'anterior será'),
                     CLAUSE.replace('endereço', 'a prefeitura informa seu endereço'),
                     CLAUSE.replace('.org.br.', '.org.br, se for homologada a contratação.'),
                     CLAUSE + '\n' + CLAUSE.replace('Exemplo', 'Outra Fundação')):
            with self.subTest(text=text), self.assertRaises(ValueError):
                executor([text])

    def test_body_page_number_and_conflicting_appointments_before_annexes(self):
        intro = 'Edital de Abertura.\nDisposições preliminares.'
        self.assertEqual(executor([intro, CLAUSE, 'ANEXO I – Modelo\n'+CLAUSE])['page'], 2)
        for pages in ([intro, 'ANEXO II – Modelo\n'+CLAUSE], [intro, CLAUSE, CLAUSE.replace('Exemplo','Outra')],
                      [CLAUSE, CLAUSE.replace('será','não será')]):
            with self.subTest(pages=pages), self.assertRaises(ValueError):
                executor(pages)

    def test_matching_event_requires_the_issuing_power_city_uf_and_concurso_as_subject(self):
        event = ROOT + 'events/145'
        anchor = f'<a href="{event}">Mais informações</a>'
        card = f'<article><h3>{TITLE}</h3>{anchor}</article>'
        bodies = {ROOT: '<title>Fundação Exemplo</title>' + card + card, event: f'<h1>{TITLE}</h1>'}

        def fetch(url, deadline):
            return Response(url, bodies[url].encode(), 200, {})

        self.assertEqual(_event(ROOT, 'Fundação Exemplo', BENEFICIARY, fetch, 10)[0][-1][0], event)
        for title in (TITLE.replace(' - SC', ' - MG'), TITLE.replace('Câmara', 'Prefeitura'),
                      TITLE.replace('de Exemplo', 'de Exemplo do Sul'), 'Não se trata de ' + TITLE,
                      'Concurso Público da Prefeitura de Outra - SC em parceria com ' + TITLE):
            with self.subTest(title=title), self.assertRaises(ValueError):
                bodies[event] = '<h1>' + title + '</h1>'
                _event(ROOT, 'Fundação Exemplo', BENEFICIARY, fetch, 10)
        bodies[ROOT] = '<title>Fundação Exemplo</title>' + card + card.replace('145', '146')
        with self.assertRaisesRegex(ValueError, 'one distinct event'):
            _event(ROOT, 'Fundação Exemplo', BENEFICIARY, fetch, 10)

    def test_identical_numbers_in_other_roles_columns_and_tables_stay_separate(self):
        amendment = ['ITEM ORIGINÁRIO ' + TABLE + BEFORE + ' ITEM RETIFICADO ' + TABLE + AFTER]
        def compare(old, new):
            compare_table_version([TABLE + old], [TABLE.rstrip() + MARK + ' ' + new], amendment, 2)

        compare(BEFORE, AFTER)
        for old, new in ((BEFORE, BEFORE.replace('Contador 10', 'Contador 12')),
                         (BEFORE, BEFORE.replace('10 10', '10 12', 1)),
                         (BEFORE, AFTER + ' com ressalva'), (BEFORE, AFTER.replace('Tesoureiro', 'Tésoureiro')),
                         (BEFORE.replace('Tesoureiro 10', 'Tesoureiro Auxiliar 10'),
                          AFTER.replace('Tesoureiro 12', 'Tesoureiro Auxiliar 12'))):
            with self.subTest(new=new), self.assertRaises(ValueError):
                compare(old, new)
        with self.assertRaises(ValueError):
            compare_table_version([TABLE + BEFORE], ['TABELA 4.9' + MARK + ' ' + AFTER], amendment, 2)

    def test_changed_visible_page_must_agree_with_the_underlying_pdf_objects(self):
        before, after = ['Ano 2026', TABLE+BEFORE], ['Ano 2026', TABLE.rstrip()+MARK+' '+AFTER]
        compare_visible_changes(before,after,before,after)
        with self.assertRaisesRegex(ValueError, 'Visible changes'):
            compare_visible_changes(before,['Ano 2027',after[1]],before,after)

    def test_added_vacancy_columns_keep_their_original_values_and_positions(self):
        signed = 'CARGO REQUISITO CHS VENCIMENTO Analista Superior 10h Inicial: R$ 100,00'
        extended = signed.replace('CHS ', 'CHS AC PcD (5%) ').replace('Inicial:', '01 + CR - Inicial:')
        new = extended.replace('10h', '20h')
        amendment = ['ITEM ORIGINÁRIO ' + TABLE + signed + ' ITEM RETIFICADO ' + TABLE + signed.replace('10h','20h')]
        compare_table_version([TABLE+extended], [TABLE.rstrip()+MARK+' '+new], amendment, 2)
        for wrong in (new.replace('- Inicial:', '1 Inicial:'), new.replace('Analista', 'Analista II'),
                      new.replace('100,00','101,00')):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                compare_table_version([TABLE+extended], [TABLE.rstrip()+MARK+' '+wrong], amendment, 2)

    def test_amendment_signature_exception_is_scoped_to_the_same_signatory_and_date(self):
        tail = 'Maria Silva Presidente da Câmara Legislativa Página 2 de 2'
        annotation = "Assinado de forma digital por MARIA SILVA:11111111111 Dados: 2026.09.12 10:00:00 -03'00' "
        original = ['Os cargos são efetivos.', 'Exemplo. ' + annotation + tail]
        offered = [original[0], 'Exemplo. ' + tail]
        self.assertTrue(same_amendment(original, offered, '2026-09-12'))
        self.assertFalse(same_amendment(original, offered, '2026-09-13'))
        self.assertFalse(same_amendment(original, [original[0].replace('são', 'sao'), offered[1]], '2026-09-12'))
        self.assertFalse(same_amendment([original[0], original[1].replace('MARIA', 'ALICE')], offered, '2026-09-12'))


@skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'Isolated migrated PostgreSQL required')
class SignedPollTests(TestCase):
    def setUp(self):
        self.db = psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True)
        self.addCleanup(self.db.close)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.event = ROOT + 'event/' + uuid4().hex
        self.offered = self.event + '/download?id=3'
        self.raw = pdf(['1.1 O Concurso Publico sera executado pela Fundacao Exemplo,',
                                 'CNPJ: 12.345.678/0001-90, endereco eletronico www.fundacaoexemplo.org.br.'])
        self.bodies = {ROOT: f'<title>Fundacao Exemplo</title><a href="{self.event}">{TITLE}</a>'.encode(),
                       self.event: f'<h1>{TITLE}</h1><a href="{self.offered}">Edital de Abertura n. 8/2026</a>'.encode(),
                       self.offered: self.raw}

    def publish(self, raw, *, url='/edital?id=', ack=True):
        act = evidence('8/2026', stage='edital_published', issuer='institution:'+digest(uuid4().bytes))
        act['identity']['kind'] = 'edital'
        act['beneficiary'].update(**BENEFICIARY, level='municipal', jurisdiction_city='4200556')
        act['source'].update(document_digest=digest(raw), url='https://diario.example.gov.br'+url+uuid4().hex)
        (self.folder/digest(raw)).write_bytes(raw)
        contest = publish_act(self.db, act)['contest_id']
        if ack:
            self.db.execute("UPDATE dentro_iaia_official_act_outbox SET acknowledged_at=now(),ack='{}' WHERE contest_id=%s",
                            (contest,))
        return contest, act

    def test_provider_quota_and_missing_key_do_not_block_signed_opening_or_duplicate_registry_evidence(self):
        contest, act = self.publish(self.raw)
        day, = self.db.execute("SELECT (clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date").fetchone()
        source = act['source']
        route = dict(edital_url=source['url'], candidate=self.event, status='evidence_ready',
                     edital_sha256=source['document_digest'], official_chain=[{'url':source['url'],'sha256':digest(self.raw)}])
        bind_referral(self.db,'municipal:legislative:42:4200556',day,route,self.fail,work=self.folder)
        with patch.dict(os.environ, DENTRO_SCOUT_OPENING_BODIES=str(self.folder)), patch.object(
                deepseek_scout, '_fetch', side_effect=lambda url, deadline: Response(url,self.bodies[url],200,{})):
            # Exhaust the paid quota independently of the deterministic official-PDF work.
            initial, = self.db.execute("SELECT count(*) FROM dentro_iaia_deepseek_scout WHERE day=%s",(day,)).fetchone()
            for i in range(max(0, 3 - initial)):
                scope = 'municipal:legislative:42:42' + str(uuid4().int % 100000).zfill(5)
                self.db.execute("""INSERT INTO dentro_iaia_official_source_discovery(scope,kind,requested_on)
                                  VALUES (%s,'banca',%s)""", (scope,day))
                self.db.execute("""INSERT INTO dentro_iaia_deepseek_scout(scope,kind,day,reference_url)
                                  VALUES (%s,'banca',%s,%s)""", (scope,day,ROOT))
                self.addCleanup(self.db.execute, "DELETE FROM dentro_iaia_official_source_discovery WHERE scope=%s",(scope,))
                self.addCleanup(self.db.execute, "DELETE FROM dentro_iaia_deepseek_scout WHERE scope=%s",(scope,))
            result = deepseek_scout.poll(self.db, '', self.folder, 'deepseek')
            self.assertEqual(result['status'], 'awaiting_credential')
            self.assertEqual(result['signed_pdf_organizer']['state'], 'linked', result)
            self.assertEqual(result['signed_pdf_organizer']['contest_id'], contest)
            self.assertEqual(deepseek_scout.poll(self.db,'sk-fixture-123',self.folder,'deepseek'), {'status':'idle'})
        self.assertEqual(self.db.execute("SELECT count(*) FROM dentro_iaia_deepseek_scout WHERE day=%s",(day,)).fetchone(),(max(3,initial),))
        def fetch(url, deadline):
            return Response(url, self.bodies[url], 200, {})
        ref = scout_signed_organizer.verify_contest(self.db,contest,day,self.folder,self.folder,fetch,apply=True)
        self.assertEqual(ref['edital_url'], source['url'])
        rows = self.db.execute("""SELECT evidence FROM dentro_iaia_official_source_history WHERE url=%s
                                 AND evidence ? 'opening_executor'""",(self.event,)).fetchall()
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0][0]['opening_executor'],dict(name='Fundacao Exemplo',cnpj='12.345.678/0001-90',page=1,root_url=ROOT))
        self.assertEqual([c['url'] for c in rows[0][0]['official_chain']],[source['url'],ROOT,self.event,self.offered])

    def test_unacknowledged_revisions_and_non_pdf_bodies_cannot_issue_network_requests(self):
        self.publish(self.raw, ack=False)
        contest,_ = self.publish(b'<p>no PDF</p>', url='/pretends.pdf?token=')
        check = scout_signed_organizer.check_one(self.db,self.folder,self.folder,self.fail)
        self.assertEqual((check['contest_id'],check['state'],check['reason']), (contest,'held','incomplete_pdf_envelope'))
        self.assertIsNone(scout_signed_organizer.check_one(self.db,self.folder,self.folder,self.fail))

    def test_revision_change_during_public_fetch_blocks_the_registry_write(self):
        contest, act = self.publish(self.raw, ack=False)
        def fetch(url, deadline):
            if url == self.event:
                update = evidence(uuid4().hex, refs=[act], stage=None, issuer=act['identity']['issuer_id'])
                update['beneficiary'] = act['beneficiary']
                publish_act(self.db, update)
            return Response(url,self.bodies[url],200,{})
        with self.assertRaisesRegex(ValueError, 'changed during'):
            scout_signed_organizer.verify_contest(self.db,contest,date.today(),self.folder,self.folder,fetch,apply=True)
        self.assertEqual(self.db.execute("SELECT count(*) FROM dentro_iaia_official_source_history WHERE url=%s",
                                         (self.event,)).fetchone(), (0,))

    def test_organizer_rate_limit_survives_another_database_connection(self):
        contest,_ = self.publish(self.raw)
        with self.db.transaction(force_rollback=True):
            job = scout_signed_organizer._claim(self.db)
            self.assertEqual(str(job[0]), contest)
        job = scout_signed_organizer._claim(self.db)
        host = 'https://' + uuid4().hex + '.org.br/'
        def limited(url, deadline):
            return Response(url,b'',429,{'retry-after':'1800'})
        with self.assertRaisesRegex(ValueError, 'HTTP 429'):
            scout_signed_organizer._paced_fetch(self.db,job,limited,host,1)
        with psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'],autocommit=True) as other:
            with self.assertRaisesRegex(ValueError, 'requested backoff'):
                scout_signed_organizer._paced_fetch(other,job,self.fail,host,1)
        self.db.execute("UPDATE dentro_iaia_pdf_organizer_check SET state='held',next_check='infinity' WHERE token=%s",(job[2],))
