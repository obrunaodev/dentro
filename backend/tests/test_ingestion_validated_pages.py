import hashlib
import json
import os
import unittest

import test_ingestion_contracts as contracts
import test_ingestion_units as units
import test_ingestion_facts as facts
from app.ingestion_extraction import reconcile_pdf
from app.ingestion_facts import extract_page_facts
from app.ingestion_units import isolated_act_pages
from app.page_validation_store import retain_candidate,retain_policy,retain_decision
from app.ingestion_projection import _workspace_facts
from app.ingestion_fact_policy import fact_policy
from app.ingestion_continuation_context import continuation_token
from app.source_registry import SourceRegistry
from app.ingestion_routes import RouteChanged
import test_ingestion_table_continuation as tables


def select_pages(repo, stages, digest=None):
    with repo.connection() as db:
        if digest is None:
            digest=db.execute('SELECT digest FROM document_page_versions LIMIT 1').fetchone()[0]
        total=db.execute('SELECT total_pages FROM ingestion_pdf_metadata WHERE digest=?',(digest,)).fetchone()[0]
        policy=retain_policy(db,'fixture','b'*64,'fixture')
        ids={}
        for number,stage in stages:
            payload=json.loads(db.execute('SELECT payload FROM document_page_versions WHERE digest=? AND page=? AND stage=?',
                (digest,number,stage)).fetchone()[0])
            payload={key:value for key,value in payload.items() if key not in ('validation','independent_verification')}
            candidate=retain_candidate(db,digest,number,stage,payload,'fixture','c'*64)
            decision=retain_decision(db,candidate,policy,[],'accepted','fixture',{})
            db.execute('INSERT INTO page_validation_selections VALUES (?,?,?,?,?,?)',
                (digest,number,policy,1,candidate,decision))
            ids[number]=(candidate,decision)
        db.execute('INSERT INTO page_validation_requirements VALUES (?,?)',(digest,policy))
    return digest,policy,ids


class DecisionUnitSQLite(unittest.TestCase):
    setUp=contracts.IngestionContractsTest.setUp
    repository=contracts.IngestionContractsTest.repository
    prepare=units.UnitAssertions.prepare
    act=units.UnitAssertions.act
    run_turn=units.UnitAssertions.run_turn
    admit_all=units.UnitAssertions.admit_all

    def test_external_closing_page_revocation_blocks_facts_and_chat(self):
        from app.ingestion_workspace_text import owned_text_batch,workspace_chat_documents
        boundary={'start_pattern':r'^BEGIN (?P<id>[A-Z0-9]+) (?P<issuer>[^\n]+)$',
                  'section_end_pattern':r'^NEXT SECTION$'}
        self.prepare([self.act('A1','Instituto Um')[:-1],
                      ['NEXT SECTION','Unrelated audit material with sufficient readable words describing a separate official publication.',
                       'This independent administrative audit concerns another institution and is outside the preceding selection.']],boundary=boundary)
        self.run_turn()
        self.admit_all()
        digest,policy,_=select_pages(self.repo,[(1,'native'),(2,'native')])
        reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile']))
        while job:=self.queue.claim(['ingestion_facts']):extract_page_facts(self.repo,job)
        with self.repo.connection() as db:
            row=dict(db.execute('SELECT * FROM contest_resources').fetchone())
            unit=json.loads(row['desired_input'])['context']['unit_locator']
            self.assertEqual(unit['end']['page'],1)
            self.assertEqual(unit['closing_evidence']['locator']['page'],2)
            count=db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0]
        self.assertEqual(len(owned_text_batch(self.repo,row['workspace_id'],row['id'])['pages']),1)
        from test_page_validation_delivery import event_for
        from app.ingestion_replay_guard import pending_replay_workspaces
        from app.page_validation_delivery import dispatch_validation_changes
        event=event_for(self.repo,digest,self.source,page=2)
        self.assertEqual(pending_replay_workspaces(self.repo,[row['workspace_id']]),{row['workspace_id']})
        dispatch_validation_changes(self.repo,batch_size=1)
        dispatch_validation_changes(self.repo,batch_size=1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_projection_targets WHERE event_id=?',(event,)).fetchone()[0],1)
        with self.assertRaises(RouteChanged):owned_text_batch(self.repo,row['workspace_id'],row['id'])
        self.assertEqual(workspace_chat_documents(self.repo,row['workspace_id'])['documents'],[])
        facts,inputs,_=_workspace_facts(self.repo,row['workspace_id'],fact_policy(self.repo)['version'])
        self.assertEqual((facts,inputs),([],[]))
        with self.repo.connection() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0],count)

    def test_multiline_closing_support_wakes_preceding_workspace(self):
        from test_page_validation_delivery import event_for
        from app.ingestion_replay_guard import pending_replay_workspaces
        boundary={'start_pattern':r'^BEGIN (?P<id>[A-Z0-9]+) (?P<issuer>Instituto (?:Um|Dois))$',
                  'heading_start_pattern':r'^BEGIN ','heading_max_lines':2,'section_end_pattern':r'^NEXT SECTION$'}
        self.prepare([self.act('A1','Instituto Um')[:-1]+['BEGIN B1'],
                      ['Instituto Dois','Concurso publico para provimento de cargos de Analista.',
                       'Edital 02/2026 com requisitos detalhados em documento oficial.','NEXT SECTION']],boundary=boundary)
        self.run_turn();self.admit_all()
        digest,_,_=select_pages(self.repo,[(1,'native'),(2,'native')])
        for _ in range(2):reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile']))
        with self.repo.connection() as db:
            rows=[dict(row) for row in db.execute('SELECT * FROM contest_resources')]
            prior=next(row for row in rows if json.loads(row['desired_input'])['context']['unit_locator']['end']['page']==1)
            closing=json.loads(prior['desired_input'])['context']['unit_locator']['closing_evidence']
            self.assertEqual(closing['locator']['page'],1)
            self.assertEqual(set(closing['supporting_pages']),{'1','2'})
        event_for(self.repo,digest,self.source,page=2)
        ids={row['workspace_id'] for row in rows}
        self.assertEqual(pending_replay_workspaces(self.repo,ids),ids)

    def test_mixed_stages_pin_owned_ranges_and_cited_facts(self):
        texts=['BEGIN A1 Instituto Um\nConcurso publico para cargos de Analista. Edital 01/2026.',
               'Cargo: Analista de informatica. Regime estatutario. Local de trabalho: AA.',
               'As inscricoes serao realizadas no periodo de 02/11/2026 a 20/11/2026.',
               'Regras do concurso publico descritas nesta publicacao oficial.\nEND A1']
        stages=('native','layout','ocr','vision')
        self.prepare([['placeholder']]*4)
        with self.repo.connection() as db:
            document=json.loads(db.execute('SELECT payload FROM resource_versions LIMIT 1').fetchone()[0])
            digest=document['sha256']
            db.execute('INSERT INTO ingestion_pdf_metadata VALUES (?,?,?)',(digest,1,4))
            for number,(stage,text) in enumerate(zip(stages,texts),1):
                db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                    (digest,number,stage,1,json.dumps({'page':number,'text':text}),json.dumps({'accepted':True}),0))
                if number>1:
                    db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                        (digest,number,'native',1,json.dumps({'page':number,'text':'Rejected'}),json.dumps({'accepted':False}),0))
        self.assertEqual(self.run_turn()[1],'complete')
        digest,policy,ids=select_pages(self.repo,list(enumerate(stages,1)))
        self.admit_all()
        self.assertEqual(reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile'])).outcome,'succeeded')
        with self.repo.connection() as db:
            association=db.execute('SELECT * FROM contest_resources').fetchone()
            pages=isolated_act_pages(db,association['id'],association['applied_generation'],digest)
            self.assertEqual([page['text'] for page in pages],texts)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_unit_validation_refs').fetchone()[0],4)
        self.assertEqual(extract_page_facts(self.repo,self.queue.claim(['ingestion_facts'])).outcome,'facts_complete')
        with self.repo.connection() as db:
            rows=db.execute('SELECT page,payload FROM ingestion_page_facts ORDER BY page').fetchall()
            self.assertEqual(len(rows),4)
            for row in rows:
                value=json.loads(row['payload'])
                self.assertEqual(value['page_validation']['decision_id'],ids[row['page']][1])

    def test_shared_page_keeps_owned_ranges_and_fences_changed_text(self):
        first=self.act('A1','Instituto Um')
        second=self.act('A2','Tribunal Dois')
        self.prepare([first+second])
        self.run_turn()
        digest,policy,ids=select_pages(self.repo,[(1,'native')])
        self.admit_all()
        for _ in range(2):
            reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile']))
        with self.repo.connection() as db:
            rows=db.execute('SELECT * FROM contest_resources ORDER BY unit_key').fetchall()
            texts=[isolated_act_pages(db,row['id'],row['applied_generation'],digest)[0]['text'] for row in rows]
            self.assertEqual(sum('Instituto Um' in text for text in texts),1)
            self.assertEqual(sum('Tribunal Dois' in text for text in texts),1)
            self.assertFalse(any('Instituto Um' in text and 'Tribunal Dois' in text for text in texts))
            candidate=json.loads(db.execute('SELECT payload FROM page_validation_candidates WHERE id=?',(ids[1][0],)).fetchone()[0])
            candidate['text']='A new heading\n'+candidate['text']
            changed=retain_candidate(db,digest,1,'native',candidate,'fixture','c'*64)
            decision=retain_decision(db,changed,policy,[],'accepted','fixture',{})
            db.execute('UPDATE page_validation_selections SET candidate_id=?,decision_id=?,generation=2',(changed,decision))
            with self.assertRaisesRegex(RouteChanged,'ownership evidence'):
                isolated_act_pages(db,rows[0]['id'],rows[0]['applied_generation'],digest)
        publisher=SourceRegistry(self.repo).get(self.source)
        publisher['authority_status']='rejected'
        SourceRegistry(self.repo).revise(publisher,publisher['revision'],'fixture revoke')
        with self.repo.connection() as db,self.assertRaises(RouteChanged):
            isolated_act_pages(db,rows[0]['id'],rows[0]['applied_generation'],digest)

    def test_default_read_starts_at_owned_physical_page(self):
        unrelated=['BEGIN X1 Instituicao Administrativa',
                   'Texto administrativo suficientemente comprido para leitura nativa segura.','END X1']
        self.prepare([unrelated]*8+[self.act()])
        self.run_turn()
        self.run_turn()
        digest,_,_=select_pages(self.repo,[(9,'native')])
        self.admit_all()
        reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile']))
        with self.repo.connection() as db:
            row=db.execute('SELECT * FROM contest_resources').fetchone()
            pages=isolated_act_pages(db,row['id'],row['applied_generation'],digest)
            self.assertEqual([page['page'] for page in pages],[9])



class DecisionFactsSQLite(unittest.TestCase):
    setUp=contracts.IngestionContractsTest.setUp
    repository=contracts.IngestionContractsTest.repository
    prepare=facts.FactsAssertions.prepare
    record=facts.FactsAssertions.record
    retain=facts.FactsAssertions.retain
    job=facts.FactsAssertions.job
    workspace=facts.FactsAssertions.workspace
    pending=facts.FactsAssertions.pending
    extracted=facts.FactsAssertions.extracted

    def test_new_decision_facts_have_citations_and_do_not_repeat(self):
        self.extracted(2)
        digest,policy,ids=select_pages(self.repo,[(1,'native'),(2,'native')])
        job=self.queue.claim(['ingestion_facts'])
        self.assertEqual(extract_page_facts(self.repo,job).outcome,'facts_complete')
        with self.repo.connection() as db:
            rows=db.execute('SELECT page,payload FROM ingestion_page_facts ORDER BY page').fetchall()
            self.assertEqual(len(rows),2)
            for row in rows:
                value=json.loads(row['payload'])
                self.assertEqual(value['page_validation']['decision_id'],ids[row['page']][1])
                self.assertTrue(value['continuation_context'].startswith(policy+':'))
                self.assertTrue(all(proof['decision_id']==ids[row['page']][1] for role in value['roles'] for proof in role['evidence']['is_it']))
            db.execute("UPDATE worker_jobs SET state='queued' WHERE id=?",(job['id'],))
        self.assertEqual(extract_page_facts(self.repo,self.queue.claim(['ingestion_facts'])).outcome,'facts_complete')

    def test_eight_page_turns_reuse_selected_decisions_without_extraction(self):
        from app.ingestion_fact_refresh import dispatch_fact_refreshes
        self.extracted(9)
        select_pages(self.repo,[(number,'native') for number in range(1,10)])
        with self.repo.connection() as db:
            turns=db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
        self.assertEqual(extract_page_facts(self.repo,self.queue.claim(['ingestion_facts'])).outcome,'facts_continued')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0],8)
        self.assertEqual(extract_page_facts(self.repo,self.queue.claim(['ingestion_facts'])).outcome,'facts_complete')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0],9)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0],turns)
        self.assertEqual(dispatch_fact_refreshes(self.repo,{self.source}),[])

    def test_changed_decision_retracts_only_its_page_and_recomputes(self):
        self.extracted(2)
        digest,policy,ids=select_pages(self.repo,[(1,'native'),(2,'native')])
        job=self.queue.claim(['ingestion_facts'])
        extract_page_facts(self.repo,job)
        with self.repo.connection() as db:
            workspace=db.execute('SELECT workspace_id FROM contest_resources').fetchone()[0]
            replacement=retain_decision(db,ids[1][0],policy,[{'role':'recheck','ordinal':0,'kind':'candidate','id':ids[1][0]}],'accepted','rechecked',{})
            db.execute('UPDATE page_validation_selections SET decision_id=?,generation=2 WHERE page=1',(replacement,))
        current,_,_= _workspace_facts(self.repo,workspace,fact_policy(self.repo)['version'])
        self.assertEqual([row['page_validation']['decision_id'] for row in current],[ids[2][1]])
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='queued' WHERE id=?",(job['id'],))
        self.assertEqual(extract_page_facts(self.repo,self.queue.claim(['ingestion_facts'])).outcome,'facts_complete')
        current,_,_=_workspace_facts(self.repo,workspace,fact_policy(self.repo)['version'])
        self.assertEqual({row['page_validation']['decision_id'] for row in current},{replacement,ids[2][1]})
        with self.repo.connection() as db:
            other=retain_policy(db,'new-policy','d'*64,'fixture')
            db.execute('UPDATE page_validation_requirements SET policy_id=?',(other,))
        self.assertEqual(_workspace_facts(self.repo,workspace,fact_policy(self.repo)['version'])[0],[])

    def test_damaged_document_does_not_hide_independent_official_evidence(self):
        from unittest.mock import patch
        from app.ingestion_admission import admit_record
        from app.ingestion_downloads import download_owned_resource
        from app.ingestion_resource_handoffs import materialize_resource
        from test_ingestion_gazette import edition_pdf
        self.extracted()
        first,_,ids=select_pages(self.repo,[(1,'native')])
        extract_page_facts(self.repo,self.queue.claim(['ingestion_facts']))
        record,=self.retain(self.record('independent',document_url='https://cdn.example.net/independent.pdf'))
        admit_record(self.repo,self.job(record))
        body=edition_pdf([['Quadro de cargos e vagas','Cargo: Tecnico de informatica',
                          'Regime estatutario. Local de trabalho: AA.','Documento oficial independente.']])
        second=hashlib.sha256(body).hexdigest()
        with patch('app.ingestion_downloads.fetch',return_value=body):
            download_owned_resource(self.repo,self.queue.claim(['ingestion_fetch']))
        materialize_resource(self.repo,self.queue.claim(['ingestion_materialize']))
        reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile']))
        select_pages(self.repo,[(1,'native')],second)
        extract_page_facts(self.repo,self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            workspace=db.execute('SELECT workspace_id FROM contest_resources LIMIT 1').fetchone()[0]
        policy=fact_policy(self.repo)['version']
        self.assertEqual({value['digest'] for value in _workspace_facts(self.repo,workspace,policy)[0]},{first,second})
        with self.repo.connection() as db:
            # Simulate damaged storage; application credentials cannot rewrite candidates.
            db.execute("UPDATE page_validation_candidates SET payload=? WHERE id=?",
                       (json.dumps({'page':1,'text':'Damaged stored text'}),ids[1][0]))
        current,_,blocked=_workspace_facts(self.repo,workspace,policy)
        self.assertFalse(blocked)
        self.assertEqual({value['digest'] for value in current},{second})

    def test_changed_selection_between_read_and_commit_cannot_publish_stale_facts(self):
        from contextlib import contextmanager
        from unittest.mock import patch
        self.extracted()
        digest,policy,ids=select_pages(self.repo,[(1,'native')])
        job=self.queue.claim(['ingestion_facts'])
        with self.repo.connection() as db:
            replacement=retain_decision(db,ids[1][0],policy,
                [{'role':'recheck','ordinal':0,'kind':'candidate','id':ids[1][0]}],'accepted','rechecked',{})
        original=self.repo.connection
        changed=False
        @contextmanager
        def connection():
            nonlocal changed
            with original() as db:
                yield db
            if not changed:
                with original() as db:
                    row=db.execute('SELECT payload FROM worker_jobs WHERE id=?',(job['id'],)).fetchone()
                    if json.loads(row['payload']).get('fact_dependencies'):
                        db.execute('UPDATE page_validation_selections SET decision_id=?,generation=2',(replacement,))
                        changed=True
        with patch.object(self.repo,'connection',side_effect=connection):
            self.assertEqual(extract_page_facts(self.repo,job).outcome,'facts_continued')
        self.assertTrue(changed)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0],0)
        self.assertEqual(extract_page_facts(self.repo,self.queue.claim(['ingestion_facts'])).outcome,'facts_complete')

    def test_valid_decision_cannot_override_revoked_source(self):
        self.extracted()
        select_pages(self.repo,[(1,'native')])
        publisher=SourceRegistry(self.repo).get(self.source)
        publisher['authority_status']='rejected'
        SourceRegistry(self.repo).revise(publisher,publisher['revision'],'fixture revoke')
        with self.assertRaises(RouteChanged):
            extract_page_facts(self.repo,self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0],0)

    def test_continued_table_pins_both_page_decisions(self):
        self.extracted(2)
        with self.repo.connection() as db:
            digest=db.execute('SELECT digest FROM document_page_versions LIMIT 1').fetchone()[0]
            for number in (1,2):
                page=tables.table_page(number,number==2)
                db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                    (digest,number,'layout',1,json.dumps(page),json.dumps({'accepted':True}),0))
        digest,policy,ids=select_pages(self.repo,[(1,'layout'),(2,'layout')])
        extract_page_facts(self.repo,self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            value=json.loads(db.execute('SELECT payload FROM ingestion_page_facts WHERE page=2').fetchone()[0])
            role,=value['roles']
            self.assertEqual([proof['decision_id'] for proof in role['evidence']['title']],[ids[2][1],ids[1][1]])
            association=db.execute('SELECT * FROM contest_resources').fetchone()
            old=continuation_token(db,self.repo,association,{'sha256':digest,'media_type':'application/pdf'},2,'layout')
            replacement=retain_decision(db,ids[1][0],policy,[{'role':'recheck','ordinal':0,'kind':'candidate','id':ids[1][0]}],'accepted','header-rechecked',{})
            db.execute('UPDATE page_validation_selections SET decision_id=?,generation=2 WHERE page=1',(replacement,))
            new=continuation_token(db,self.repo,association,{'sha256':digest,'media_type':'application/pdf'},2,'layout')
            self.assertNotEqual(old,new)
            self.assertIn(replacement,new)



@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class DecisionUnitPostgres(DecisionUnitSQLite):
    repository=contracts.IngestionPostgresTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class DecisionFactsPostgres(DecisionFactsSQLite):
    repository=contracts.IngestionPostgresTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL') and os.environ.get('DENTRO_OFFICIAL_PAGE65_PDF')
                     and os.environ.get('DENTRO_OFFICIAL_PAGE65_RESPONSE'),'Private original PDF and PostgreSQL required')
class OfficialDecisionFactsPostgres(unittest.TestCase):
    prepare=facts.FactsAssertions.prepare
    record=facts.FactsAssertions.record
    retain=facts.FactsAssertions.retain
    job=facts.FactsAssertions.job
    workspace=facts.FactsAssertions.workspace
    pending=facts.FactsAssertions.pending

    def test_original_url_decision_reaches_registered_fact_worker(self):
        from pathlib import Path
        from unittest.mock import patch
        import test_page_validation_jobs as jobs
        from app.worker import execute_job
        from app.job_queue import JobQueue
        from app.ingestion_downloads import download_owned_resource
        from app.ingestion_resource_handoffs import materialize_resource
        from app.ingestion_facts import request_page_facts
        case=jobs.ValidationPostgresCommitTest('test_official_pdf_through_registered_worker')
        self.addCleanup(case.doCleanups)
        case.setUp()
        job=case.prepare_worker_job(official=True)
        with patch.dict(os.environ,{'DENTRO_DATA_DIR':case.folder.name}):
            self.assertEqual(execute_job(case.repo,job,str(Path(case.folder.name)/'catalog.json')).outcome,'succeeded')
        self.repo=case.repo
        self.repo.database_url=case.owner_url
        self.queue=JobQueue(self.repo)
        _,download=self.pending()
        with patch('app.ingestion_downloads.fetch',return_value=Path(os.environ['DENTRO_OFFICIAL_PAGE65_PDF']).read_bytes()):
            download_owned_resource(self.repo,download)
        materialize_resource(self.repo,self.queue.claim(['ingestion_materialize']))
        with self.repo.connection() as db:
            selection=db.execute('SELECT * FROM page_validation_selections').fetchone()
            decision=db.execute('SELECT reason FROM page_validation_decisions WHERE id=?',(selection['decision_id'],)).fetchone()
            self.assertEqual(decision['reason'],'url_continuation_verified')
            association=db.execute('SELECT * FROM contest_resources').fetchone()
            request_page_facts(db,self.repo,association)
        # Fixture ownership is synthetic; the PDF, positional proof and decision use real bytes.
        self.repo.database_url=case.application_url
        result=execute_job(self.repo,self.queue.claim(['ingestion_facts']),str(Path(case.folder.name)/'catalog.json'))
        self.assertEqual(result.outcome,'facts_complete')
        with self.repo.connection() as db:
            row=db.execute('SELECT page,payload FROM ingestion_page_facts').fetchone()
            self.assertEqual(row['page'],65)
            value=json.loads(row['payload'])
            self.assertEqual(value['page_validation']['decision_id'],selection['decision_id'])
            self.assertEqual(value['digest'],selection['document_sha256'])
            self.assertEqual(value['roles'],[])
            self.assertEqual(value['events'],[])


class AllocationDecisionCitations(unittest.TestCase):
    def test_allocation_count_pins_current_and_header_decisions(self):
        import test_ingestion_allocation_tables as allocations
        case=allocations.AllocationTableTest('test_owned_page_fact_retains_count_and_predecessor_citations')
        case.setUp()
        for page in (case.previous,case.page):
            page['validation'].update(candidate_id=str(page['page'])*64,decision_id=str(page['page']+1)*64,policy_id='f'*64)
        document={'url':'https://official.example.org/notice.pdf','sha256':'a'*64,'owned_first_page':1}
        page={**case.page,'_stage':'layout','_predecessor':case.previous}
        reference={'role_terms':['Informática'],'policy':{'generic_role_families':['Analista']}}
        from app.ingestion_facts import _page_facts
        value=_page_facts(document,page,reference,[],None,'whole')
        table,=value['allocation_tables']
        self.assertEqual(table['total'],60)
        self.assertEqual(table['header']['decision_id'],case.previous['validation']['decision_id'])
        self.assertEqual(table['table']['decision_id'],case.page['validation']['decision_id'])
