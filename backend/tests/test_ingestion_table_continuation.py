import copy
import json
import os
import time
import unittest
from unittest.mock import patch

from app.document_quality import POLICY_VERSION
from app.ingestion_fact_refresh import dispatch_fact_refreshes
from app.ingestion_facts import extract_page_facts
from app.ingestion_role_facts import extract_role_facts
from app.ingestion_table_continuation import continuation_rows
from app.ingestion_projection import _workspace_facts
from app.ingestion_fact_policy import fact_policy
from app.ingestion_fact_context import fact_context
from app.ingestion_continuation_context import continuation_token, predecessor_page
from test_ingestion_facts import FactsAssertions
from test_ingestion_role_tables import docling_table, REFERENCE, STATES, HEADERS
import test_ingestion_contracts as contracts


def table_page(number, continuation=False):
    rows = [['Técnico de Informática', '', '3', 'Médio', 'Estatutário', 'AA']]
    table = docling_table(rows=rows)
    table['prov'][0]['page_no'] = number
    prefix = 'Quadro de vagas (continuação)' if continuation else 'Quadro de cargos e vagas'
    if continuation:
        table['data']['num_rows'] -= 1
        table['data']['table_cells'] = [cell for cell in table['data']['table_cells'] if cell['start_row_offset_idx'] > 0]
        for cell in table['data']['table_cells']:
            cell['start_row_offset_idx'] -= 1
            cell['end_row_offset_idx'] -= 1
        # Two data rows satisfy Docling's minimum supported table dimensions.
        extra = copy.deepcopy(table['data']['table_cells'])
        for cell in extra:
            cell['start_row_offset_idx'] = 1
            cell['end_row_offset_idx'] = 2
            if cell['start_col_offset_idx'] == 0:
                cell['text'] = 'Assistente administrativo'
        table['data']['table_cells'].extend(extra)
        table['data']['num_rows'] = 2
    text = prefix + '\n' + (' | '.join(HEADERS) + '\n' if not continuation else '') + ' | '.join(rows[0])
    return {'page': number, 'text': text, 'validation': {'accepted': True}, 'layout': {'tables': [table]}}


class ContinuedTableTest(unittest.TestCase):
    def test_headerless_continuation_has_two_physical_page_citations(self):
        previous, page = table_page(8), table_page(9, True)
        document = {'url': 'https://publisher.example.org/opening.pdf', 'sha256': 'a' * 64, 'pages': [page], 'unit_key': 'whole'}
        self.assertEqual(extract_role_facts(document, REFERENCE, STATES), [])
        role, = extract_role_facts(document, REFERENCE, STATES, previous_page=previous)
        self.assertEqual(role['title'], 'Técnico de Informática')
        self.assertEqual(role['regime'], 'statutory')
        self.assertEqual(role['workplaces'][0]['state'], 'AA')
        self.assertEqual([proof['page'] for proof in role['evidence']['title']], [9, 8])
        self.assertNotIn('Cargo | Especialidade | Vagas', role['evidence']['title'][0]['passage'])
        self.assertEqual(role['evidence']['title'][0]['passage'], 'Técnico de Informática |  | 3 | Médio | Estatutário | AA')
        self.assertIn('Cargo | Especialidade | Vagas', role['evidence']['title'][1]['passage'])
        self.assertEqual(role['evidence']['title'][0]['table_locator']['row_index'], 0)
        self.assertEqual(role['evidence']['title'][1]['table_locator']['header_rows'], [0])
        self.assertTrue(all(proof['unit_key'] == 'whole' for proof in role['evidence']['title']))

    def test_adjacent_pages_in_one_bounded_document_batch_keep_both_citations(self):
        pages = [table_page(8), table_page(9, True)]
        document = {'url': 'https://publisher.example.org/opening.pdf', 'sha256': 'a' * 64, 'pages': pages}
        roles = extract_role_facts(document, REFERENCE, STATES)
        self.assertEqual(len(roles), 2)
        self.assertEqual([proof['page'] for proof in roles[1]['evidence']['title']], [9, 8])

    def test_a_continuation_does_not_inherit_a_blank_role_or_workplace(self):
        previous, page = table_page(8), table_page(9, True)
        for cell in page['layout']['tables'][0]['data']['table_cells']:
            if cell['start_col_offset_idx'] in (0, 5):
                cell['text'] = ''
        self.assertEqual(continuation_rows(page, previous), [])

    def test_an_it_requirement_cannot_turn_a_continued_admin_job_into_an_it_role(self):
        previous, page = table_page(8), table_page(9, True)
        for cell in page['layout']['tables'][0]['data']['table_cells']:
            if cell['start_col_offset_idx'] == 0:
                cell['text'] = 'Assistente administrativo'
            elif cell['start_col_offset_idx'] == 3:
                cell['text'] = 'Informática básica'
        document = {'url': 'https://publisher.example.org/opening.pdf', 'sha256': 'a' * 64, 'pages': [page]}
        self.assertEqual(extract_role_facts(document, REFERENCE, STATES, previous_page=previous), [])

    def test_absent_marker_gap_syllabus_and_changed_columns_are_rejected(self):
        previous = table_page(8)
        for change in ('marker', 'gap', 'syllabus', 'width', 'header', 'ownership'):
            page = table_page(9, True)
            if change == 'marker':
                page['text'] = page['text'].replace('Quadro de vagas (continuação)', 'Outras informações')
            elif change == 'gap':
                page['page'] = 10
            elif change == 'syllabus':
                page['text'] = page['text'].replace('\n', '\nConteúdo programático\n', 1)
            elif change == 'width':
                page['layout']['tables'][0]['data']['num_cols'] += 1
            elif change == 'header':
                page['layout']['tables'][0]['data']['table_cells'][0]['column_header'] = True
            else:
                page['layout']['tables'][0]['prov'].append({'page_no': 10})
            with self.subTest(change=change):
                self.assertEqual(continuation_rows(page, previous), [])


class ContinuedTablePipelineAssertions:
    prepare = FactsAssertions.prepare
    record = FactsAssertions.record
    retain = FactsAssertions.retain
    job = FactsAssertions.job
    workspace = FactsAssertions.workspace
    pending = FactsAssertions.pending
    extracted = FactsAssertions.extracted

    def retained_pages(self, count=9):
        self.extracted(count)
        with self.repo.connection() as db:
            row = db.execute('SELECT digest FROM document_page_versions LIMIT 1').fetchone()
            self.digest = row['digest']
            for number, continued in ((count - 1, False), (count, True)):
                page = table_page(number, continued)
                db.execute("UPDATE document_page_versions SET validation=? WHERE digest=? AND page=? AND stage='native'",
                           (json.dumps({'accepted': False}), self.digest, number))
                db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                           (self.digest, number, 'layout', POLICY_VERSION, json.dumps(page), json.dumps(page['validation']), int(time.time())))

    def saved(self, page):
        with self.repo.connection() as db:
            row = db.execute('SELECT payload FROM ingestion_page_facts WHERE page=? ORDER BY policy_version DESC LIMIT 1', (page,)).fetchone()
        return json.loads(row['payload']) if row else None

    def test_continuation_crosses_eight_page_turn_without_reextracting_pdf(self):
        self.retained_pages()
        with self.repo.connection() as db:
            turns = db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
        self.assertEqual(extract_page_facts(self.repo, self.queue.claim(['ingestion_facts'])).outcome, 'facts_continued')
        self.assertIsNone(self.saved(9))
        self.assertEqual(extract_page_facts(self.repo, self.queue.claim(['ingestion_facts'])).outcome, 'facts_complete')
        role, = self.saved(9)['roles']
        self.assertEqual([proof['page'] for proof in role['evidence']['title']], [9, 8])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], turns)

    def test_same_stage_predecessor_layout_change_retracts_continued_facts(self):
        self.retained_pages(2)
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        self.assertEqual(len(self.saved(2)['roles']), 1)
        with self.repo.connection() as db:
            previous = json.loads(db.execute('SELECT payload FROM document_page_versions WHERE digest=? AND page=1 AND stage=\'layout\'', (self.digest,)).fetchone()[0])
            previous['layout']['tables'][0]['data']['num_cols'] += 1
            db.execute('UPDATE document_page_versions SET payload=? WHERE digest=? AND page=1 AND stage=\'layout\'', (json.dumps(previous), self.digest))
            workspace = db.execute('SELECT workspace_id FROM contest_resources').fetchone()[0]
        facts, _, _ = _workspace_facts(self.repo, workspace, fact_policy(self.repo)['version'])
        self.assertFalse(any(fact.get('continuation_context') not in (None, 'none') for fact in facts))
        self.assertEqual(len(dispatch_fact_refreshes(self.repo, [self.source])), 1)
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        self.assertEqual(self.saved(2)['roles'], [])

    def test_same_stage_continuation_row_change_retracts_the_old_role(self):
        self.retained_pages(2)
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        self.assertEqual(len(self.saved(2)['roles']), 1)
        with self.repo.connection() as db:
            row = db.execute("SELECT payload FROM document_page_versions WHERE digest=? AND page=2 AND stage='layout'", (self.digest,)).fetchone()
            page = json.loads(row[0])
            for cell in page['layout']['tables'][0]['data']['table_cells']:
                if cell['start_col_offset_idx'] == 0:
                    cell['text'] = 'Assistente administrativo'
            db.execute("UPDATE document_page_versions SET payload=? WHERE digest=? AND page=2 AND stage='layout'", (json.dumps(page), self.digest))
        self.assertEqual(len(dispatch_fact_refreshes(self.repo, [self.source])), 1)
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        self.assertEqual(self.saved(2)['roles'], [])

    def test_late_accepted_header_reparses_only_the_continuation(self):
        self.retained_pages(2)
        with self.repo.connection() as db:
            db.execute("UPDATE document_page_versions SET validation=? WHERE digest=? AND page=1 AND stage='layout'", (json.dumps({'accepted': False}), self.digest))
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        self.assertEqual(self.saved(2)['roles'], [])
        self.assertTrue(self.saved(2)['continuation_context'].endswith(':missing'))
        with self.repo.connection() as db:
            db.execute("UPDATE document_page_versions SET validation=? WHERE digest=? AND page=1 AND stage='layout'", (json.dumps({'accepted': True}), self.digest))
        self.assertEqual(len(dispatch_fact_refreshes(self.repo, [self.source])), 1)
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        self.assertEqual(len(self.saved(2)['roles']), 1)

    def test_invalidated_layout_is_replaced_by_accepted_native_page(self):
        self.retained_pages(2)
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        self.assertEqual(len(self.saved(2)['roles']), 1)
        with self.repo.connection() as db:
            db.execute("UPDATE document_page_versions SET validation=? WHERE digest=? AND page=2 AND stage='layout'", (json.dumps({'accepted': False}), self.digest))
            db.execute("UPDATE document_page_versions SET validation=? WHERE digest=? AND page=2 AND stage='native'", (json.dumps({'accepted': True}), self.digest))
            workspace = db.execute('SELECT workspace_id FROM contest_resources').fetchone()[0]
        facts, _, _ = _workspace_facts(self.repo, workspace, fact_policy(self.repo)['version'])
        self.assertFalse(any(proof['page'] == 2 for fact in facts for role in fact['roles'] for proof in role['evidence']['title']))
        self.assertEqual(len(dispatch_fact_refreshes(self.repo, [self.source])), 1)
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        facts, _, _ = _workspace_facts(self.repo, workspace, fact_policy(self.repo)['version'])
        page_roles = [role['title'] for fact in facts for role in fact['roles'] if any(proof['page'] == 2 for proof in role['evidence']['title'])]
        self.assertEqual(page_roles, ['Analista de informatica'])

    def test_accepted_layout_keeps_priority_when_native_becomes_valid(self):
        self.retained_pages(2)
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            db.execute("UPDATE document_page_versions SET validation=? WHERE digest=? AND page=2 AND stage='native'", (json.dumps({'accepted': True}), self.digest))
            workspace = db.execute('SELECT workspace_id FROM contest_resources').fetchone()[0]
        facts, _, _ = _workspace_facts(self.repo, workspace, fact_policy(self.repo)['version'])
        titles = [role['title'] for fact in facts for role in fact['roles'] if any(proof['page'] == 2 for proof in role['evidence']['title'])]
        self.assertEqual(titles, ['Técnico de Informática'])
        self.assertEqual(dispatch_fact_refreshes(self.repo, [self.source]), [])

    def test_projection_stage_cursor_preserves_a_replacement_at_eight_row_boundary(self):
        self.retained_pages(9)
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            db.execute("UPDATE document_page_versions SET validation=? WHERE digest=? AND page=8 AND stage='layout'", (json.dumps({'accepted': False}), self.digest))
            db.execute("UPDATE document_page_versions SET validation=? WHERE digest=? AND page=8 AND stage='native'", (json.dumps({'accepted': True}), self.digest))
            workspace = db.execute('SELECT workspace_id FROM contest_resources').fetchone()[0]
        dispatch_fact_refreshes(self.repo, [self.source])
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        facts, _, _ = _workspace_facts(self.repo, workspace, fact_policy(self.repo)['version'])
        page_roles = [role['title'] for fact in facts for role in fact['roles'] if any(proof['page'] == 8 for proof in role['evidence']['title'])]
        self.assertEqual(page_roles, ['Analista de informatica'])

    def test_changed_ninth_page_dependency_revives_exhausted_work_only_once(self):
        self.retained_pages(9)
        job = self.queue.claim(['ingestion_facts'])
        self.assertEqual(extract_page_facts(self.repo, job).outcome, 'facts_continued')
        with self.repo.connection() as db:
            payload = json.loads(db.execute('SELECT payload FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()[0])
            self.assertEqual([item['page'] for item in payload['fact_dependencies']], [9])
            db.execute("UPDATE worker_jobs SET state='dead',attempts=max_attempts WHERE id=?", (job['id'],))
        self.assertEqual(dispatch_fact_refreshes(self.repo, [self.source]), [])
        with self.repo.connection() as db:
            row = db.execute("SELECT payload FROM document_page_versions WHERE digest=? AND page=8 AND stage='layout'", (self.digest,)).fetchone()
            previous = json.loads(row[0])
            previous['layout']['tables'][0]['data']['num_cols'] += 1
            db.execute("UPDATE document_page_versions SET payload=? WHERE digest=? AND page=8 AND stage='layout'", (json.dumps(previous), self.digest))
        self.assertEqual(len(dispatch_fact_refreshes(self.repo, [self.source])), 1)
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead',attempts=max_attempts WHERE id=?", (job['id'],))
        self.assertEqual(dispatch_fact_refreshes(self.repo, [self.source]), [])
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='queued',attempts=0 WHERE id=?", (job['id'],))
        self.assertEqual(extract_page_facts(self.repo, self.queue.claim(['ingestion_facts'])).outcome, 'facts_complete')
        self.assertEqual(self.saved(9)['roles'], [])

    def test_stale_fact_payloads_consume_projection_budget_before_token_lookups(self):
        self.retained_pages(9)
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            rows = db.execute('SELECT page,payload FROM ingestion_page_facts WHERE page<=4').fetchall()
            for row in rows:
                payload = json.loads(row['payload'])
                payload['continuation_context'] = 'stale'
                payload['padding'] = 'x' * 80000
                db.execute('UPDATE ingestion_page_facts SET payload=? WHERE page=?', (json.dumps(payload), row['page']))
            workspace = db.execute('SELECT workspace_id FROM contest_resources').fetchone()[0]
        with patch('app.ingestion_projection.continuation_token', wraps=continuation_token) as lookup:
            facts, inputs, blocked = _workspace_facts(self.repo, workspace, fact_policy(self.repo)['version'])
        self.assertEqual((facts, inputs, blocked), ([], [], True))
        self.assertLessEqual(lookup.call_count, 3)
        self.assertGreater(lookup.call_count, 0)

    def test_an_unowned_previous_page_has_no_dependency_or_table_access(self):
        self.retained_pages(2)
        with self.repo.connection() as db:
            association = dict(db.execute('SELECT * FROM contest_resources LIMIT 1').fetchone())
            document = {'sha256': self.digest}
            association['unit_key'] = 'an-unrelated-act'
            token = continuation_token(db, self.repo, association, document, 2, 'layout')
            self.assertTrue(token.endswith(':missing'))
            self.assertIsNone(predecessor_page(db, self.repo, association, document, {'page': 2, '_continuation_context': token}))

    def test_predecessor_changes_during_parse_fence_the_result_and_queue_retry(self):
        self.retained_pages(2)
        calls = 0
        def read_context(db, association, target):
            nonlocal calls
            calls += 1
            if calls == 2:
                row = db.execute("SELECT payload FROM document_page_versions WHERE digest=? AND page=1 AND stage='layout'", (self.digest,)).fetchone()
                value = json.loads(row[0])
                value['text'] += '\nA corrected page footer.'
                db.execute("UPDATE document_page_versions SET payload=? WHERE digest=? AND page=1 AND stage='layout'", (json.dumps(value), self.digest))
            return fact_context(db, association, target)
        with patch('app.ingestion_facts.fact_context', side_effect=read_context):
            self.assertEqual(extract_page_facts(self.repo, self.queue.claim(['ingestion_facts'])).outcome, 'facts_continued')
        self.assertIsNone(self.saved(2))
        self.assertEqual(extract_page_facts(self.repo, self.queue.claim(['ingestion_facts'])).outcome, 'facts_complete')
        self.assertEqual(len(self.saved(2)['roles']), 1)


class ContinuedTableSqliteTest(ContinuedTablePipelineAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ContinuedTablePostgresTest(ContinuedTablePipelineAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
