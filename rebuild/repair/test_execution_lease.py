"""Real PG race proof for first acquisition without relying on the policy advisory lock."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import threading
import unittest
from uuid import uuid4

import psycopg

from rebuild.extraction.execution import acquire
from rebuild.institutions.source import digest


class FirstInsertRace(unittest.TestCase):
    def test_only_one_first_claim_can_own_the_global_token(self):
        rendezvous = threading.Barrier(2)
        key = digest(uuid4().bytes)
        class Synchronized(psycopg.Connection):
            def execute(self,query,*args,**kwargs):
                result = super().execute(query,*args,**kwargs)
                if str(query).lstrip().startswith('SELECT state,attempts,expires_at>clock_timestamp()'):
                    rendezvous.wait(timeout=5)
                return result
        def caller():
            token = uuid4()
            with Synchronized.connect(os.environ['DATABASE_DSN'],autocommit=True,
                    password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as connection:
                with connection.transaction():
                    state,_ = acquire(connection,key,token,60)
                return state,token
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _:caller(),range(2)))
        self.assertEqual(sorted(state for state,_ in results),['busy','leased'])
        with psycopg.connect(os.environ['DATABASE_DSN'],autocommit=True,
                password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as connection:
            token,attempts,lifetime = connection.execute('''SELECT lease_token,attempts,lifetime_attempts
                FROM public.dentro_iaia_native_execution_lease WHERE cache_key=%s''',(key,)).fetchone()
        self.assertEqual(token,next(token for state,token in results if state=='leased'))
        self.assertEqual((attempts,lifetime),(1,1))
