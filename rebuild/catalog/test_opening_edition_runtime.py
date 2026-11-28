"""Verify signed-year contest isolation and exact opening replay on PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import unittest
from uuid import uuid4

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import connect
from rebuild.catalog import test_contest_identity_runtime as fixture
from rebuild.catalog.contest_identity_store import assign_contest_identity, read_contest_identity
from rebuild.catalog.contest_opening import opening_edition, opening_edition_key, opening_key


class OpeningEditionPolicyTests(unittest.TestCase):
    def test_signed_year_keys_normalize_serial_and_ignore_later_publication(self):
        observation = {'issuer':{'institution_id':'institution:issuer'},
                       'opening':{'number':'0001','act_date':'2024-12-30'},
                       'publication':{'publication_date':'2025-01-02'}}
        legacy = opening_key(observation)
        edition = opening_edition_key(observation)
        self.assertEqual(opening_edition(observation),('institution:issuer',1,2024))
        observation['opening']['number'] = '1/2024'
        self.assertEqual(opening_key(observation),legacy)
        self.assertEqual(opening_edition_key(observation),edition)
        observation['opening'].update(number='1',act_date='2025-01-01')
        self.assertEqual(opening_key(observation),legacy)
        self.assertNotEqual(opening_edition_key(observation),edition)
        observation['opening']['number'] = '1/2024'
        with self.assertRaisesRegex(ValueError,'exact signed calendar year'):
            opening_edition(observation)


class OpeningEditionRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.retained = fixture.ContestIdentityTests()
        cls.retained.setUpClass()
        cls.connection = cls.retained.connection

    @classmethod
    def tearDownClass(cls):
        cls.retained.tearDownClass()

    def proof(self, document):
        raw,policy,stop = document
        return self.retained.review(*self.retained.admitted(raw,policy),((0,stop),))

    def test_concurrent_same_serial_two_signed_years_assign_two_contests(self):
        serial = str(10_000_000+uuid4().int%80_000_000)
        documents = [self.retained.synthetic_document(serial,year=year) for year in (2024,2025)]
        proofs = [self.proof(document) for document in documents*2]
        barrier = Barrier(len(proofs))

        def assign(proof):
            with connect() as connection:
                barrier.wait(8)
                contest = assign_contest_identity(connection,proof)
                self.assertEqual(contest['status'],'assigned',contest)
                return contest['contest_id']

        with ThreadPoolExecutor(max_workers=len(proofs)) as pool:
            first,second,first_alias,second_alias = list(pool.map(assign,proofs))
        self.assertEqual(first,first_alias)
        self.assertEqual(second,second_alias)
        self.assertNotEqual(first,second)
        for proof,contest in zip(proofs,(first,second,first_alias,second_alias)):
            self.assertEqual(read_contest_identity(self.connection,proof)['contest_id'],contest)
        keys = self.connection.execute('''SELECT contest_id,opening_key,anchor_key
            FROM public.dentro_iaia_contest_opening WHERE review_proof_id=ANY(%s::char(64)[])''',(proofs,)).fetchall()
        for contest in (first,second):
            edition_keys = [(key,anchor) for value,key,anchor in keys if str(value)==contest]
            self.assertEqual(len(edition_keys),2)
            self.assertEqual(len({key for key,_ in edition_keys}),1)
            self.assertEqual(sum(anchor is not None for _,anchor in edition_keys),1)

    def test_suffix_matches_signed_year_and_database_reserves_the_edition(self):
        serial = str(10_000_000+uuid4().int%80_000_000)
        document = self.retained.synthetic_document(serial+'/2025',year=2025)
        proof = self.proof(document)
        anchor = assign_contest_identity(self.connection,proof)
        self.assertEqual(anchor['status'],'assigned')
        wrong = self.retained.synthetic(serial+'/2024',year=2025)
        self.assertEqual(assign_contest_identity(self.connection,wrong)['reason'],'unsupported_scoped_identity')
        duplicate = self.proof(document)
        observation = anchor['observation']
        with self.assertRaises(UniqueViolation) as rejected,self.connection.transaction():
            self.connection.execute('''INSERT INTO public.dentro_iaia_contest_opening
                (review_proof_id,contest_id,anchor_proof_id,opening_key,observation,observation_digest)
                VALUES (%s,%s,%s,%s,%s,%s)''',(duplicate,uuid4(),duplicate,digest(uuid4().bytes),
                                             Jsonb(observation),digest(canonical(observation))))
        self.assertEqual(rejected.exception.diag.constraint_name,'dentro_iaia_contest_opening_signed_edition')
        self.assertEqual(self.retained.rows([duplicate]),[])
        self.assertEqual(assign_contest_identity(self.connection,duplicate)['contest_id'],anchor['contest_id'])

    def test_later_print_and_same_signed_year_disputes_do_not_open_new_edition(self):
        serial = str(10_000_000+uuid4().int%80_000_000)
        origin = self.retained.synthetic(serial)
        baseline = assign_contest_identity(self.connection,origin)
        self.assertEqual(baseline['status'],'assigned')
        alternatives = [self.retained.synthetic(serial,published_on='2025-01-05'),
                        self.retained.synthetic(serial,day=12),self.retained.synthetic(serial,subject='Técnico Judiciário'),
                        self.retained.synthetic('0'+serial+'/2024')]
        for proof in alternatives:
            with self.subTest(proof=proof):
                self.assertEqual(assign_contest_identity(self.connection,proof)['reason'],'conflicting_opening_proof')
        self.assertEqual(self.retained.rows(alternatives),[])
        self.assertEqual(read_contest_identity(self.connection,origin)['contest_id'],baseline['contest_id'])
