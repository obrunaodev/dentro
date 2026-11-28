"""Verify collective projection and retained member status in isolated PostgreSQL."""
from copy import deepcopy
import os
from unittest import TestCase, skipUnless

from rebuild.catalog.database import connect
from rebuild.catalog.lifecycle_preview import _PAGE
from rebuild.catalog.official_receiver import receive_official

from rebuild.catalog.test_lifecycle_wire import snapshot
from rebuild.catalog.test_official_receiver import _envelope, _id, _lane
from rebuild.catalog.lifecycle_wire import VERSION


@skipUnless(os.environ.get('DENTRO_TEST_COLLECTIVE_VPS') == '1', 'Dedicated collective VPS candidate required')
class CollectiveCatalogTests(TestCase):
    def test_role_coverage_moves_one_catalog_entry_to_history_only_when_complete(self):
        item = snapshot(contest_id=_id())
        opening = item['acts'][0]
        opening['identity'].update(kind='edital', identifier=item['contest_id'])
        opening['lifecycle'] = 'edital_published'
        opening['facts']['collective_authorizations'] = [
            {**opening['identity'], 'kind':'portaria', 'identifier':_id(), 'signed_on':'2026-10-01'}
            for _ in range(2)]
        sequence = _lane()[0] + 1
        with connect('vps') as db:
            db.autocommit = True
            for revision in (1, 2, 3):
                current = deepcopy(item)
                complete = revision == 3
                current.update(revision=revision, lifecycle='finalized' if complete else 'edital_published')
                current['acts'][0]['facts']['role_homologation'] = {
                    'verified':revision, 'total':3, 'complete':complete, 'gap_count':3-revision,
                    'report_digest':str(revision)*64,
                }
                envelope = _envelope(current, sequence+revision-1, VERSION)
                ack = receive_official(db,envelope)
                self.assertEqual(ack, receive_official(db,envelope))
                for history in (False, True):
                    rows = db.execute(_PAGE, ('00000000-0000-0000-0000-000000000000', history, 100)).fetchall()
                    self.assertEqual([row[2] for row in rows if str(row[1]) == item['contest_id']],
                                     [revision] if history == complete else [])

    def test_collective_replay_projects_one_parent_with_distinct_member_statuses(self):
        children = [snapshot(contest_id=_id()) for _ in range(2)]
        for number, child in enumerate(children, 1):
            child['acts'][0]['identity'].update(kind='portaria', identifier=child['contest_id'])
            child['beneficiary']['name'] = f'Órgão {number}'
        members = [child['acts'][0]['identity'] for child in children]
        parent = snapshot(contest_id=_id())
        parent['lifecycle'] = 'edital_published'
        parent['acts'][0].update(lifecycle='edital_published', facts={'collective_authorizations': members})
        parent['acts'][0]['identity'].update(kind='edital', identifier=parent['contest_id'])

        advanced = {**children[1], 'revision': 2, 'lifecycle': 'committee_formed'}
        original = children[1]['acts'][0]
        advanced['acts'] = [original, {**original, 'lifecycle': 'committee_formed',
                            'identity': {**original['identity'], 'identifier': _id()}}]
        partial = {**parent, 'revision': 2}
        opening = parent['acts'][0]
        partial['acts'] = [opening, {**opening, 'lifecycle': None, 'facts': {},
                           'identity': {**opening['identity'], 'identifier': _id()},
                           'references': [opening['identity']], 'published_on': '2026-11-06'}]
        sequence = _lane()[0] + 1
        with connect('vps') as db:
            for offset, payload in enumerate([children[0], parent, children[1], advanced, partial]):
                envelope = _envelope(payload, sequence + offset, VERSION)
                first = receive_official(db, envelope)
                self.assertEqual(first, receive_official(db, envelope))
            rows = db.execute(_PAGE, ('00000000-0000-0000-0000-000000000000', False, 100)).fetchall()
            relevant = {parent['contest_id'], *(child['contest_id'] for child in children)}
            row, = [row for row in rows if str(row[1]) in relevant]
            self.assertEqual(str(row[1]), parent['contest_id'])
            self.assertEqual(row[4]['lifecycle'], 'edital_published')
            self.assertEqual({(member['beneficiary']['name'], member['lifecycle']) for member in row[-1]},
                             {('Órgão 1', 'authorized'), ('Órgão 2', 'committee_formed')})

            db.commit()
            original = children[0]['acts'][0]
            separate = {**original, 'identity': {**original['identity'], 'kind': 'edital', 'identifier': _id()},
                        'lifecycle': 'edital_published', 'published_on': '2026-11-07'}
            own_opening = {**children[0], 'revision': 2, 'lifecycle': 'edital_published',
                           'acts': [original, separate]}
            receive_official(db, _envelope(own_opening, sequence + 5, VERSION))
            rows = db.execute(_PAGE, ('00000000-0000-0000-0000-000000000000', False, 100)).fetchall()
            self.assertEqual({str(row[1]) for row in rows if str(row[1]) in relevant},
                             {parent['contest_id'], children[0]['contest_id']})
