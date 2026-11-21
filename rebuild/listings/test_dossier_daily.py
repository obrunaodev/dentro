"""Replay a new signed PDF through the daily worker and real page validation."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from os import environ

import psycopg

from rebuild.catalog.act_delivery import publish_act
from rebuild.catalog.lifecycle_preferences import lotation_match
from rebuild.catalog.test_availability_wire import opening_snapshot
from rebuild.events.act_snapshots import _head
from rebuild.institutions.source import digest
from rebuild.listings.dossier_daily import tick
from rebuild.listings.dossier_extraction import Worker
from rebuild.listings.test_dossier_extraction import _pdf


_DB = environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN')


def _fixture_pdf(lines):
    commands = b' 0 -22 Td '.join(f'({line}) Tj'.encode('latin1') for line in lines)
    return _pdf(b'BT /F1 12 Tf 50 730 Td ' + commands + b' ET')


class _Objects(dict):
    def read(self, checksum):
        return self.get(checksum)


def _cities(db):
    checksum = 'b' * 64
    db.execute("""INSERT INTO dentro_iaia_geography_snapshot
        (snapshot_digest,first_retrieved_at,last_retrieved_at,source_documents,classification,counts)
        VALUES (%s,now(),now(),'[]','{}','{}')""", (checksum,))
    for row in [('region','3','Sudeste',None,'region',None), ('uf','33','Rio de Janeiro','RJ','state','ibge:region:3'),
                ('locality','3304201','Resende',None,'municipality','ibge:uf:33'),
                ('locality','3306305','Volta Redonda',None,'municipality','ibge:uf:33')]:
        level, code, *_ = row
        db.execute('INSERT INTO dentro_iaia_geography VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                   (f'ibge:{level}:{code}', *row, checksum, checksum))


@skipUnless(_DB, 'isolated PostgreSQL test DSN is required')
class DailyDossierTests(TestCase):
    def test_opening_and_amendment_index_and_publish_once(self):
        storage = _Objects()
        opening = opening_snapshot()['acts'][0]
        opening['facts']['workplace_ufs'] = ['33']
        role = 'FUNCAO: ANALISTA DE SISTEMAS'
        old = 'LOCAIS DAS VAGAS: Resende/RJ'
        new = 'LOCAIS DAS VAGAS: Volta Redonda/RJ'
        first = _fixture_pdf(['EDITAL DE CONCURSO PUBLICO', role, old])
        second = _fixture_pdf(['ERRATA', 'Onde se le:', role, old, 'Leia-se:', role, new,
                               'Os demais itens do edital permanecem mantidos.'])
        amendment = {**opening, 'identity':{**opening['identity'], 'kind':'publicacao',
                     'identifier':'2ª Retificação'}, 'published_on':'2026-11-05', 'lifecycle':None,
                     'references':[opening['identity']], 'facts':{}}
        for act, raw, name in ((opening, first, 'editais'), (amendment, second, 'amendments')):
            key = digest(raw)
            storage[key] = raw
            act['source'] = {**act['source'], 'url':f'https://example.gov.br/{name}.pdf', 'document_digest':key}
        worker = Worker(storage)
        self.addCleanup(worker.close)
        with psycopg.connect(_DB, autocommit=True) as db, db.transaction(force_rollback=True), TemporaryDirectory() as work:
            _cities(db)
            contest = publish_act(db, opening)['contest_id']

            def run():
                db.execute("UPDATE dentro_iaia_signed_dossier_daily SET next_attempt=clock_timestamp()")
                return tick(db, worker, storage, Path(work))

            self.assertEqual(run()['cpu'], {'ready':1, 'indexed':1})
            status = run()['state']
            self.assertEqual(status, 'complete', db.execute(
                'SELECT issue FROM dentro_iaia_signed_dossier_daily ORDER BY generation').fetchall())
            published = _head(db, contest)
            self.assertEqual(lotation_match(published, ['3304201'], career_filtered=True), 'confirmed')

            publish_act(db, amendment, contest_id=contest)
            self.assertEqual(lotation_match(_head(db, contest), ['3304201'], career_filtered=True), 'unresolved')
            self.assertEqual(run()['cpu'], {'ready':1, 'indexed':1})
            status = run()['state']
            self.assertEqual(status, 'complete', db.execute(
                'SELECT issue FROM dentro_iaia_signed_dossier_daily ORDER BY generation').fetchall())
            updated = _head(db, contest)
            self.assertEqual(lotation_match(updated, ['3306305'], career_filtered=True), 'confirmed')
            self.assertNotEqual(lotation_match(updated, ['3304201'], career_filtered=True), 'confirmed')
            for _ in range(3):
                run()
            self.assertEqual(_head(db, contest), updated)
            count, = db.execute("SELECT count(*) FROM dentro_iaia_dossier_extraction_unit WHERE state='indexed'").fetchone()
            self.assertEqual(count, 2)

    def test_acquisition_failure_spends_four_attempts_without_index_or_publication(self):
        class Unavailable:
            def read(self, checksum):
                raise OSError('fixture storage unavailable')

        act = opening_snapshot()['acts'][0]
        act['source']['url'] = 'https://example.gov.br/pending.pdf'
        storage = Unavailable()
        worker = Worker(storage)
        self.addCleanup(worker.close)
        with psycopg.connect(_DB, autocommit=True) as db, db.transaction(force_rollback=True), TemporaryDirectory() as work:
            contest = publish_act(db, act)['contest_id']
            for expected in ('pending', 'pending', 'pending', 'held'):
                db.execute("UPDATE dentro_iaia_signed_dossier_daily SET next_attempt=clock_timestamp()")
                self.assertEqual(tick(db, worker, storage, Path(work))['state'], expected)
                self.assertEqual(tick(db, worker, storage, Path(work))['state'], 'idle')
            self.assertEqual(db.execute("""SELECT attempts,issue FROM dentro_iaia_signed_dossier_daily
                WHERE contest_id=%s""", (contest,)).fetchone(), (4, 'fixture storage unavailable'))
            self.assertEqual(_head(db, contest)['revision'], 1)
            self.assertEqual(db.execute('SELECT count(*) FROM dentro_iaia_dossier_extraction_unit').fetchone(), (0,))
