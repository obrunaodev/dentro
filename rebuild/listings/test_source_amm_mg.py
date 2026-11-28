"""Verify dated AMM-MG originals, office boundaries and shared scope attribution."""

from copy import deepcopy
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase
from unittest.mock import patch

from rebuild.core.encoding import canonical, digest
from rebuild.listings import amm_mg_issuer_coverage as coverage, source_amm_mg as publisher
from rebuild.listings.date_range import observe
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response, SourceFailure


DAY = date(2026, 11, 24)
EXEC = 'municipal:executive:31:3121902'
LEG = 'municipal:legislative:31:3121902'
WRONG = 'municipal:legislative:31:3140001'
OTHER = 'municipal:legislative:32:3200001'
PLACES = {EXEC: ('Divinésia', 'MG'), LEG: ('Divinésia', 'MG'), WRONG: ('Mariana', 'MG'), OTHER: ('Divinésia', 'ES')}
LANDING = b'''<form id="formCalendario" method="post" action="/amm-mg/materia/calendario">
<select name="calendar[day]"></select><select name="calendar[month]"></select>
<select name="calendar[year]"></select><input name="calendar[_token]" value="abcdefghijklmnopqrstuvwx"></form>'''
COOKIE = 'PHPSESSID=exampleabcdefghijkl'


def listing(extra):
    identity = 122 if extra else 121
    suffix = 'a' if extra else ''
    file = f'publicado_{identity}_2026-11-24_' + 'a' * 32
    row = {'id': identity, 'numero_edicao': '4407' + suffix, 'link_diario': file,
           'data_circulacao': DAY.isoformat(), 'url_arquivo': publisher.STORAGE}
    return {'edicao': [row], 'url_arquivos': publisher.STORAGE, 'data_controle': DAY.isoformat()}


def issue(number):
    cover = f'Minas Gerais, 24 de Novembro de 2026 • Diário Oficial dos Municípios Mineiros • ANO XVIII | Nº {number}'
    if number[-1].isalpha():
        cover += ' - Edição Extraordinária'
    return [f'''{cover}
ESTADO DE MINAS GERAIS
CÂMARA MUNICIPAL DE DIVINÉSIA - MG
PORTARIA 47
Um ato da Câmara
http://www.diariomunicipal.com.br/amm-mg 1''', f'''Publicado por:
Nome de exemplo
Código Identificador:01A23B45
ESTADO DE MINAS GERAIS
CONSÓRCIO EXEMPLO
CÂMARA MUNICIPAL DE MARIANA
Publicado por:
Outro nome
Código Identificador:11223344
{cover}
http://www.diariomunicipal.com.br/amm-mg 2''']


class AmmMgTests(TestCase):
    def test_printed_act_spans_pages_and_rejects_neighbor_or_wrong_masthead(self):
        pages = issue('4407')
        self.assertEqual(publisher.printed_issuers(pages, DAY, '4407'),
                         {'camara municipal de divinesia - mg': {'page': 1, 'article_code': '01A23B45'}})
        self.assertFalse(publisher.printed_issuers([pages[0], pages[1].replace('Publicado por:', 'Outro texto:')],
                                                 DAY, '4407'))
        with self.assertRaisesRegex(ValueError, 'printed date and edition'):
            publisher.printed_issuers(pages, DAY, '4406')
        duplicate = pages[0].splitlines()[0].replace('Gerais,', 'Gerais ,')
        old_layout = [page.replace('Gerais,', 'Gerais ,') for page in pages]
        self.assertEqual(publisher.printed_issuers([old_layout[0] + '\n' + duplicate, old_layout[1]], DAY, '4407'),
                         publisher.printed_issuers(pages, DAY, '4407'))

    def test_listing_must_bind_exact_day_id_and_original_storage(self):
        body = listing(False)
        self.assertEqual(len(publisher.originals(json.dumps(body).encode(), DAY, False)), 1)
        for field, value in [('id', 7), ('data_circulacao', '2026-11-25'), ('url_arquivo', 'https://elsewhere.gov.br/')]:
            with self.subTest(field=field):
                bad = deepcopy(body)
                bad['edicao'][0][field] = value
                with self.assertRaisesRegex(ValueError, 'identity differs'):
                    publisher.originals(json.dumps(bad).encode(), DAY, False)

    def _observe(self, directory, *, uncertain_extra=False):
        urls = {publisher.STORAGE + listing(extra)['edicao'][0]['link_diario'] + '.pdf':
                listing(extra)['edicao'][0]['numero_edicao'].encode() for extra in (True, False)}

        def network(url, method, body, headers, limit, deadline, **kwargs):
            if url == publisher.ROOT:
                self.assertEqual((method, body, headers), ('GET', None, {}))
                return Response(url, LANDING, 200, {'set-cookie': COOKIE + '; path=/; secure'})
            if url in (publisher.CALENDAR, publisher.CALENDAR + '/extra'):
                self.assertEqual((method, headers['cookie']), ('POST', COOKIE))
                self.assertTrue(body.startswith(b'calendar%5Bday%5D=24&calendar%5Bmonth%5D=11'))
                extra = url.endswith('/extra')
                payload = {'error': 'Ocorreu um erro inesperado!'} if extra and uncertain_extra else listing(extra)
                return Response(url, json.dumps(payload).encode(), 200, {})
            self.assertEqual(headers, {})
            return Response(url, urls[url], 200, {'content-type': 'application/pdf'})

        def fetch(root, profile, directory, deadline, **kwargs):
            return OfficialFetch(root, profile, directory, deadline, network=network, **kwargs)

        with patch.object(publisher, '_pdf_text', side_effect=lambda raw, *_a, **_k: issue(raw.decode())):
            return observe((publisher.ROOT_ID, publisher.ROOT, publisher.PROFILE, DAY), (DAY, DAY),
                           directory, {}, monotonic() + 60, fetch_class=fetch)

    def test_shared_receipt_marks_only_current_printed_legislature(self):
        with TemporaryDirectory() as directory:
            payload = self._observe(Path(directory))
        self.assertEqual(payload['state'], 'checked')
        self.assertEqual(len(payload['original_documents']), 2)
        self.assertNotIn(COOKIE, json.dumps(payload))
        target = {'root': publisher.ROOT_ID, 'url': publisher.ROOT, 'profile': publisher.PROFILE}
        inputs = digest(canonical([publisher.ROOT_ID, publisher.ROOT, publisher.PROFILE, DAY.isoformat()]))
        _, proof = next(coverage.witnesses(DAY, payload, PLACES))
        proofs = [(scope, digest(canonical(proof)), proof) for scope in PLACES]

        def attested(body):
            return list(coverage.attested_issuers(target, DAY, inputs, digest(canonical(body)), body, proofs, PLACES))

        self.assertEqual([scope for scope, *_ in attested(payload)], [LEG, LEG])
        payload['requests'] = [row for row in payload['requests'] if row['method'] != 'POST']
        self.assertFalse(attested(payload))

    def test_unknown_extra_keeps_day_partial_and_retains_regular_scope_witness(self):
        with TemporaryDirectory() as directory:
            payload = self._observe(Path(directory), uncertain_extra=True)
        self.assertEqual(payload['state'], 'partial')
        self.assertEqual([scope for scope, _ in coverage.witnesses(DAY, payload, PLACES)], [LEG])

    def test_transport_rejects_calendar_body_outside_bound_session(self):
        with TemporaryDirectory() as directory:
            fetch = OfficialFetch(publisher.ROOT, publisher.PROFILE, Path(directory), monotonic() + 60)
            with self.assertRaisesRegex(SourceFailure, 'unverified_amm_mg_calendar_form'):
                publisher.calendar(fetch, extra=False, body=b'malformed', cookie=COOKIE)

    def test_postgres_registers_and_attributes_printed_scope(self):
        from psycopg import connect
        from psycopg.types.json import Jsonb
        from rebuild.listings.shared_issuer_coverage import shared_observations

        dsn = os.environ.get('DENTRO_TEST_DISCOVERY_DSN')
        if not dsn:
            self.skipTest('Isolated PostgreSQL required')
        with TemporaryDirectory() as directory:
            payload = self._observe(Path(directory))
        target = {'root': publisher.ROOT_ID, 'url': publisher.ROOT, 'profile': publisher.PROFILE, 'lookback': 1}
        inputs = digest(canonical([publisher.ROOT_ID, publisher.ROOT, publisher.PROFILE, DAY.isoformat()]))
        receipt = digest(canonical(payload))
        observed = datetime(2026, 11, 25, 18, tzinfo=timezone.utc)
        key, run = 'c' * 64, 'd' * 64
        result = {'run_id': run, 'root_id': publisher.ROOT_ID['id'], 'task_count': 1, 'states': {'checked': 1},
                  'failed_retries': 0, 'retries_pending': 0, 'checkpoint_file': 'stored'}
        with connect(dsn, autocommit=True) as connection:
            coverage.register_checkpoint(connection, DAY, target, (1, inputs, receipt, payload))
            self.assertEqual(connection.execute("""SELECT scope FROM dentro_iaia_official_source_history
                WHERE url=%s AND evidence->>'verification'=%s""", (publisher.ROOT, publisher.PROOF)).fetchall(), [(LEG,)])
            connection.execute("""INSERT INTO dentro_iaia_source_recheck_schedule
                (schedule_key,kind,target,first_day,due_day,available_at)
                VALUES (%s,'range',%s,%s,%s,%s)""", (key, Jsonb(target), observed.date(), observed.date(), observed))
            connection.execute("""INSERT INTO dentro_iaia_date_range_checkpoint
                (run_id,root_id,publication_day,attempt,input_digest,receipt_digest,payload)
                VALUES (%s,%s,%s,1,%s,%s,%s)""", (run, publisher.ROOT_ID['id'], DAY, inputs, receipt, Jsonb(payload)))
            connection.execute("""INSERT INTO dentro_iaia_source_recheck_observation
                (schedule_key,observation_day,state,result,target) VALUES (%s,%s,'complete',%s,%s)""",
                (key, observed.date(), Jsonb(result), Jsonb(target)))
            self.assertEqual([row[0] for row in shared_observations(connection, observed, PLACES)], [LEG])
            connection.execute("UPDATE dentro_iaia_source_recheck_schedule SET enabled=false WHERE schedule_key=%s", (key,))
            self.assertFalse(list(shared_observations(connection, observed, PLACES)))
