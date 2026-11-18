"""Exercise the isolated PostgreSQL policy snapshot against stored reference heads."""

import os
import re
import unittest
from uuid import uuid4

from psycopg.types.json import Jsonb

from database import connect
from rebuild.extraction.queue import advance_policy

from .official_native_freshness import _policy_status, read_official_native_freshness
from .official_wire import validate_envelope
from .wire import digest


def _snapshot(connection):
    with connection.transaction():
        lane = connection.execute('SELECT * FROM public.dentro_iaia_transfer_lane').fetchall()
        events = [connection.execute(query).fetchall() for query in (
            '''SELECT sequence,envelope,envelope_digest,ack,acknowledged_at
               FROM public.dentro_iaia_transfer_outbox ORDER BY sequence''',
            '''SELECT sequence,envelope,envelope_digest,ack,acknowledged_at
               FROM public.dentro_iaia_official_outbox ORDER BY sequence''',
            '''SELECT sequence,envelope,envelope_digest,ack,acknowledged_at
               FROM public.dentro_iaia_official_withdrawal ORDER BY sequence''',
        )]
    return lane, events


def _stored_reference(connection, contest, revision, policy):
    # These synthetic heads reuse retained foreign keys to exercise only the stored policy comparison.
    with connection.transaction():
        allocated, = connection.execute('''SELECT allocated FROM public.dentro_iaia_transfer_lane
            WHERE stream='iaia-events' FOR UPDATE''').fetchone()
        template, = connection.execute('''SELECT envelope FROM public.dentro_iaia_official_outbox
            WHERE sequence=1''').fetchone()
        payload = {**template['payload'], 'contest_id': contest, 'revision': revision}
        message = {**template, 'message_id': str(uuid4()), 'sequence': allocated + 1,
                   'payload': payload, 'payload_digest': digest(payload)}
        validate_envelope(message)
        fingerprint = digest({key: value for key, value in payload.items() if key != 'revision'})
        connection.execute('''INSERT INTO public.dentro_iaia_official_outbox
            (sequence,message_id,contest_id,revision,act_id,offering_id,opening_proof_id,role_proof_id,
            offering_association_id,source_key,listing_key,route_generation,scan_id,run_id,native_policy_revision,
            origin_id,qualification_id,receipt_binding,received_at,evidence_digest,envelope,envelope_digest)
            SELECT %s,%s,%s,%s,act_id,offering_id,opening_proof_id,role_proof_id,offering_association_id,
            source_key,listing_key,route_generation,scan_id,run_id,%s,origin_id,qualification_id,receipt_binding,
            received_at,%s,%s,%s FROM public.dentro_iaia_official_outbox WHERE sequence=1''',
            (message['sequence'],message['message_id'],contest,revision,policy,
             digest([fingerprint, policy]),Jsonb(message),digest(message)))
        connection.execute("UPDATE public.dentro_iaia_transfer_lane SET allocated=%s WHERE stream='iaia-events'",
                           (message['sequence'],))
    return message['sequence']


class NativePolicyStatusTests(unittest.TestCase):
    def test_missing_and_unsupported_policy_are_distinct(self):
        self.assertEqual(_policy_status(1, 1, None, None, None), 'missing_native_policy')
        self.assertEqual(_policy_status(1, 1, None, 1, 2), 'unsupported_native_policy')


class NativePolicySnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        identity = (r'host=dentro-rebuild-b11-e3nativefresh[a-z0-9-]*-iaia-db-1 port=5432 '
                    r'dbname=dentro_iaia user=dentro_iaia_app')
        if not re.fullmatch(identity,os.environ.get('DATABASE_DSN','')):
            raise unittest.SkipTest('Dedicated native policy verification candidate required')

    def test_missing_or_withdrawn_reference_is_reported_before_policy_match(self):
        with connect('iaia') as reader:
            with reader.transaction():
                contest, = reader.execute('SELECT contest_id FROM public.dentro_iaia_official_outbox WHERE sequence=1').fetchone()
            before = _snapshot(reader)
            absent = read_official_native_freshness(reader,str(uuid4()))
            self.assertEqual((absent['status'],absent['reference_revision']),('missing_reference',None))
            withdrawn = read_official_native_freshness(reader,str(contest))
            self.assertEqual((withdrawn['status'],withdrawn['reference_sequence'],withdrawn['withdrawal_sequence']),
                             ('reference_withdrawn',1,2))
            self.assertEqual(_snapshot(reader),before)

    def test_rollback_commit_and_new_heads_use_only_committed_policy_and_preserve_wire(self):
        with connect('iaia') as reader, connect('iaia') as writer:
            with writer.transaction():
                current, = writer.execute('SELECT max(revision) FROM public.dentro_iaia_native_policy').fetchone()
            older = str(uuid4())
            sequence = _stored_reference(writer,older,1,current)
            before = _snapshot(reader)
            matched = read_official_native_freshness(reader,older)
            self.assertEqual((matched['status'],matched['reference_sequence']),('native_policy_matches',sequence))
            with writer.transaction(force_rollback=True):
                writer.execute('SELECT pg_advisory_xact_lock(1313042)')
                writer.execute('''INSERT INTO public.dentro_iaia_native_policy (revision,rule_version,reason)
                    VALUES (%s,1,'Isolated tentative native policy')''',(current+1,))
                self.assertEqual(read_official_native_freshness(reader,older),matched)
            self.assertEqual(read_official_native_freshness(reader,older),matched)

            newer = advance_policy(writer,current,'Isolated committed native policy revision')
            outdated = read_official_native_freshness(reader,older)
            self.assertEqual((outdated['status'],outdated['stored_native_policy_revision'],
                              outdated['current_native_policy_revision']),('requires_requalification',current,newer))
            self.assertEqual(_snapshot(reader),before)

            sibling = str(uuid4())
            _stored_reference(writer,sibling,1,newer)
            independent = read_official_native_freshness(reader,sibling)
            self.assertEqual(independent['status'],'native_policy_matches')
            self.assertEqual(read_official_native_freshness(reader,older),outdated)
            refreshed = _stored_reference(writer,older,2,newer)
            with_latest = _snapshot(reader)
            current_head = read_official_native_freshness(reader,older)
            self.assertEqual((current_head['status'],current_head['reference_sequence'],current_head['reference_revision']),
                             ('native_policy_matches',refreshed,2))
            self.assertEqual(read_official_native_freshness(reader,sibling),independent)
            self.assertEqual(_snapshot(reader),with_latest)
