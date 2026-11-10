import hashlib
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from app.ingestion_admission import admit_record, admission_decision
from app.ingestion_authority import publisher_scope
from app.ingestion_authorizations import retain_authorization_links
from app.ingestion_registry import validate_reader_result
from app.ingestion_merge import merge_workspaces
from app.ingestion_resources import record_version
from app.ingestion_work import begin_association, complete_association, request_association
from app.ingestion_routes import capture_routes, set_route, RouteChanged
from app.ingestion_storage import transaction
from app.source_registry import SourceRegistry
from collectors.protocols import parse_json
from collectors.registry import validate_source
from collectors.sources import archive_response
from platform_fixtures import seed_registry
import test_ingestion_contracts as contracts


class AdmissionAssertions:
    def test_social_document_field_creates_no_owned_resource(self):
        self.prepare()
        with self.assertRaisesRegex(ValueError, 'Unsafe configured document URL'):
            self.retain(self.record(document_url='https://www.youtube.com/edital.pdf'))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_fetch'").fetchone()[0], 0)

    def prepare(self, institution='Instituto de Pesquisa', role='institution'):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder.name + '/archive'})
        environment.start()
        self.addCleanup(environment.stop)
        seed = seed_registry(self.repo, folder.name)
        self.source = seed['id']
        set_route(self.repo, 'source:' + self.source, 'v2', 0, {'reason': 'isolated admission fixture'})
        self.registry = SourceRegistry(self.repo)
        entry = self.registry.get(self.source)
        entry.update(kind='institution', authority_status='approved')
        entry['authority_review'] = {'reviewer_id': 1, 'evidence_url': entry['url'],
            'verified_namespace': entry['url'], 'verified_scope': publisher_scope(entry), 'verified_institution': institution}
        entry['definition'].update(adapter='json', role=role, path_prefix='/journal')
        entry['definition']['config'] = {'items_path': 'items',
            'record_mapping': {'id_path': 'id', 'kind': 'contest_candidate', 'end_path': 'end'},
            'fields': {name: name for name in ('title', 'url', 'institution', 'excerpt', 'published_at', 'original_published_at', 'document_url')}}
        self.registry.revise(entry, entry['revision'], 'verified admission fixture')
        self.entry = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})

    def record(self, native='one', notice='01/2026', **changes):
        return {'id': native, 'title': 'Concurso público — Edital ' + notice,
            'url': 'https://publisher.example.org/journal/concurso/' + native,
            'excerpt': 'Provimento de cargos de Analista. Requisitos em anexo.',
            'institution': 'Instituto de Pesquisa', 'published_at': '2026-11-04',
            'original_published_at': '2026-10-01', **changes}

    def retain(self, *rows, checked_at=None):
        body = json.dumps({'items': rows, 'end': True}).encode()
        digest = hashlib.sha256(body).hexdigest()
        archive = archive_response('admission_fixture', body, digest)
        records, _ = parse_json(body, validate_source(self.entry['definition']), self.entry['definition']['url'])
        records = [{**record, 'listing_evidence': {'url': self.entry['definition']['url'],
                    'sha256': digest, 'archive_key': archive}} for record in records]
        with patch.dict('os.environ', {'DENTRO_PROGRESSIVE_EXTRACTION': '0'}):
            self.repo.record_source_run(self.source, {'status': 'partial', 'checked_at': '2026-11-04T12:00:00Z' if checked_at is None else checked_at,
                                                     'metadata_only': True, 'observations': records})
        return records

    def job(self, record):
        with transaction(self.repo) as db:
            revision = db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?',
                                  (self.source, record['record_key'])).fetchone()[0]
            fence = capture_routes(db, ['shared-resources', 'source:' + self.source], 'v2')
            self.queue.enqueue('ingestion_admission', 'admit:' + record['record_key'], {'source_id': self.source,
                'record_key': record['record_key'], 'record_revision': revision, '_ingestion_fence': fence}, transaction=db)
        return self.queue.claim(['ingestion_admission'])

    def workspace(self, record):
        with self.repo.connection() as db:
            row = db.execute('SELECT w.* FROM contest_workspaces w JOIN discovery_records r ON r.workspace_id=w.id '
                             'WHERE r.source_id=? AND r.record_key=?', (self.source, record['record_key'])).fetchone()
        return dict(row)

    def test_grouped_and_prefixed_dated_headers_keep_canonical_identity(self):
        self.prepare()
        records = self.retain(
            self.record('grouped', title='EDITAL Nº 1.077, DE 6 DE OUTUBRO DE 2026', excerpt='Concurso público para provimento de cargos.'),
            self.record('plain', title='EDITAL Nº 1077/2026', excerpt='Concurso público para provimento de cargos.'),
            self.record('prefixed', title='EDITAL XYZ Nº 1, DE 8 DE OUTUBRO DE 2026', excerpt='Concurso público para provimento de cargos.'))
        workspaces = []
        for record, expected in zip(records, ('1077/2026', '1077/2026', '1/2026'), strict=True):
            self.assertEqual(admit_record(self.repo, self.job(record)).outcome, 'admitted')
            workspace = self.workspace(record)
            self.assertEqual(json.loads(workspace['payload'])['notice_id'], expected)
            workspaces.append(workspace['id'])
        self.assertEqual(workspaces[0], workspaces[1])
        self.assertNotEqual(workspaces[0], workspaces[2])

    def test_generic_role_is_admitted_without_it_words_and_with_literal_identity(self):
        self.prepare()
        record, = self.retain(self.record())
        job = self.job(record)
        self.assertIsNotNone(admit_record(self.repo, job))
        payload = json.loads(self.workspace(record)['payload'])
        self.assertEqual(payload['identity_state'], 'confirmed')
        self.assertEqual(payload['notice_id'], '1/2026')
        self.assertIn('it_roles', payload['eligibility']['unknown_fields'])
        self.assertEqual(payload['status'], 'unknown')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()[0], 'succeeded')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM workspace_publications').fetchone()[0], 1)

    def test_distinct_editions_sharing_url_are_not_merged(self):
        self.prepare()
        first, second = self.retain(self.record('one'), self.record('two', '02/2026',
            url='https://publisher.example.org/journal/concurso/one'))
        for record in (first, second):
            admit_record(self.repo, self.job(record))
        self.assertNotEqual(self.workspace(first)['id'], self.workspace(second)['id'])

    def test_same_confirmed_edition_from_two_records_has_one_workspace(self):
        self.prepare()
        first, second = self.retain(self.record('one'), self.record('another', '1/2026'))
        for record in (first, second):
            admit_record(self.repo, self.job(record))
        self.assertEqual(self.workspace(first)['id'], self.workspace(second)['id'])

    def test_later_identity_confirmation_keeps_alias_and_merges_the_provisional_duplicate(self):
        self.prepare()
        first, = self.retain(self.record(institution=None))
        admit_record(self.repo, self.job(first))
        old = self.workspace(first)['id']
        second, = self.retain(self.record('another'))
        admit_record(self.repo, self.job(second))
        canonical = self.workspace(second)['id']
        first, = self.retain(self.record())
        admit_record(self.repo, self.job(first))
        merger = self.queue.claim(['ingestion_merge'])
        self.assertEqual(merger['payload']['alias_id'], old)
        self.assertEqual(merger['payload']['canonical_id'], canonical)
        merge_workspaces(self.repo, old, canonical, merger['payload']['proof'], merger)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT canonical_id FROM contest_workspaces WHERE id=?', (old,)).fetchone()[0], canonical)
        self.assertEqual(self.workspace(first)['id'], canonical)

    def test_one_record_with_a_new_literal_edition_does_not_overwrite_its_previous_edition(self):
        self.prepare()
        first, = self.retain(self.record())
        admit_record(self.repo, self.job(first))
        old = self.workspace(first)['id']
        second, = self.retain(self.record(notice='02/2026'))
        admit_record(self.repo, self.job(second))
        self.assertNotEqual(self.workspace(second)['id'], old)
        with self.repo.connection() as db:
            self.assertEqual(json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (old,)).fetchone()[0])['notice_id'], '1/2026')

    def test_rediscovery_does_not_erase_applied_facts_or_dirty_unchanged_projection(self):
        self.prepare()
        record, = self.retain(self.record())
        admit_record(self.repo, self.job(record))
        workspace = self.workspace(record)
        payload = json.loads(workspace['payload'])
        payload.update(status='registration_open', facts={'salary': {'amount': 10000, 'page': 4}})
        with self.repo.connection() as db:
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(payload), workspace['id']))
            generation = db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?', (workspace['id'],)).fetchone()[0]
        record, = self.retain(self.record())
        admit_record(self.repo, self.job(record))
        self.assertEqual(json.loads(self.workspace(record)['payload']), payload)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?', (workspace['id'],)).fetchone()[0], generation)

    def test_unknown_issuer_stays_provisional_instead_of_using_source_label(self):
        self.prepare()
        record, = self.retain(self.record(institution=None))
        admit_record(self.repo, self.job(record))
        payload = json.loads(self.workspace(record)['payload'])
        self.assertIsNone(payload['institution_id'])
        self.assertIsNone(payload['institution'])
        self.assertEqual(payload['identity_state'], 'provisional')

    def test_recent_amendment_cannot_reset_original_publication_window(self):
        self.prepare()
        record, = self.retain(self.record('old', '1/2010', original_published_at='2010-01-01'))
        admit_record(self.repo, self.job(record))
        with self.repo.connection() as db:
            row = db.execute('SELECT outcome,workspace_id FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()
            self.assertEqual(row['outcome'], 'original_publication_before_window')
            self.assertIsNone(row['workspace_id'])

    def test_missing_date_is_not_invented_from_fetch_or_amendment_date(self):
        self.prepare()
        record, = self.retain(self.record(original_published_at=None))
        admit_record(self.repo, self.job(record))
        payload = json.loads(self.workspace(record)['payload'])
        self.assertIsNone(payload['original_published_at'])
        self.assertIn('original_publication_date', payload['eligibility']['unknown_fields'])

    def test_generic_archive_and_multiple_editions_do_not_create_workspace(self):
        self.prepare()
        first, second = self.retain(self.record('archive', title='Concursos 2026'),
            self.record('mixed', title='Concurso público — Edital 01/2026 e Edital 02/2026'))
        self.assertIsNotNone(admit_record(self.repo, self.job(first)))
        self.assertIsNone(admit_record(self.repo, self.job(second)))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM workspace_record_links').fetchone()[0], 0)

    def test_numbered_authorization_channel_accepts_issuer_summary(self):
        self.prepare(role='authorization')
        record, = self.retain(self.record(title='PORTARIA MGI Nº 5.092, DE 22 DE JUNHO DE 2026',
            excerpt='Autoriza a realização de concurso público para provimento de cargos do quadro de pessoal da Agência Nacional de Proteção de Dados.',
            original_published_at=None))
        admit_record(self.repo, self.job(record))
        payload = json.loads(self.workspace(record)['payload'])
        self.assertEqual(payload['kind'], 'authorization')
        self.assertEqual(payload['authorization_reference'], '5092/2026')

    def test_summary_requires_numbered_order_and_authorization_channel(self):
        title = 'PORTARIA MGI Nº 5.092, DE 22 DE JUNHO DE 2026'
        summary = 'Autoriza a realização de concurso público para provimento de cargos do quadro de pessoal da Agência Nacional de Proteção de Dados.'
        base = {'record': {'title': title, 'excerpt': summary, 'record_type': 'contest_candidate'},
                'definition': {'role': 'authorization', 'config': {}}, 'publisher': {'kind': 'institution'}}
        self.assertEqual(admission_decision(base)['kind'], 'authorization')
        for text in ('Não autoriza a realização de concurso público.',
                     'Poderá autorizar a realização de concurso público.',
                     summary + ' A autorização depende de aprovação.'):
            base['record']['excerpt'] = text
            self.assertNotEqual(admission_decision(base).get('kind'), 'authorization')
        base['record']['excerpt'] = summary
        base['record']['title'] = 'Aviso de concurso público'
        self.assertNotEqual(admission_decision(base).get('kind'), 'authorization')
        base['record']['title'] = title
        base['definition']['role'] = 'institution'
        self.assertNotEqual(admission_decision(base).get('kind'), 'authorization')

    def test_numbered_selection_heading_excludes_temporary_teacher(self):
        self.prepare()
        title = 'EDITAL Nº 754, DE 26 DE OUTUBRO DE 2026'
        excerpt = ('EDITAL DE PROCESSO SELETIVO SIMPLIFICADO PARA SELEÇÃO DE\n PROFESSOR SUBSTITUTO. '
                   'Inscrições para contratação por tempo determinado.')
        record, = self.retain(self.record(title=title, excerpt=excerpt))
        self.assertEqual(admit_record(self.repo, self.job(record)).outcome, 'exclude')
        with self.repo.connection() as db:
            row = db.execute('SELECT outcome,workspace_id FROM discovery_records WHERE record_key=?',
                             (record['record_key'],)).fetchone()
        self.assertEqual(row['outcome'], 'temporary_selection')
        self.assertIsNone(row['workspace_id'])

    def test_official_selection_announcement_excludes_with_hierarchy_reader(self):
        context = {'record': {'title':'Edital 2/2026 – Concurso para Professor Substituto',
                              'record_type':'contest_candidate',
                              'excerpt':'A diretora torna público o Processo Seletivo Simplificado para a seleção de professor substituto.'},
                   'definition': {'config':{'record_reader':{'mode':'institution_hierarchy'}}, 'role':'institution'},
                   'publisher':{'kind':'institution'}}
        self.assertEqual(admission_decision(context), {'action':'exclude', 'reason':'temporary_selection'})

    def test_negated_or_future_selection_heading_is_not_excluded(self):
        context = {'record': {'title':'Edital nº 2/2026', 'record_type':'contest_candidate',
                              'excerpt':'Não se trata de edital de processo seletivo simplificado para seleção de professor substituto.'},
                   'definition': {'config':{}, 'role':'institution'}, 'publisher':{'kind':'institution'}}
        self.assertEqual(admission_decision(context)['action'], 'inspect')
        context['record']['excerpt'] = 'Poderá haver edital de processo seletivo simplificado para seleção de professor substituto.'
        self.assertEqual(admission_decision(context)['action'], 'inspect')

    def test_temporary_heading_does_not_exclude_an_actual_concurso(self):
        self.prepare()
        text = ('Concurso público de cargos efetivos. Antigo edital de processo seletivo simplificado '
                'para seleção de professor substituto encerrou-se.')
        record, = self.retain(self.record(title='Edital nº 1/2026', excerpt=text))
        self.assertEqual(admit_record(self.repo, self.job(record)).outcome, 'admitted')

    def test_authorization_is_separate_event_without_invented_it_roles(self):
        self.prepare(role='authorization')
        record, = self.retain(self.record(title='Fica autorizado concurso público para provimento de cargos', original_published_at=None))
        admit_record(self.repo, self.job(record))
        payload = json.loads(self.workspace(record)['payload'])
        self.assertEqual(payload['kind'], 'authorization')
        self.assertEqual(payload['status'], 'authorized')
        self.assertIsNone(payload['notice_id'])
        self.assertIn('it_roles', payload['eligibility']['unknown_fields'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM workspace_authorizations').fetchone()[0], 1)

    def test_authorization_quantity_is_retained_with_its_record_revision(self):
        self.prepare(role='authorization')
        record, = self.retain(self.record(title='Portaria 29/2025. Fica autorizado concurso público.',
            excerpt='O concurso foi autorizado pela Portaria 29/2025. São 17 vagas para o cargo de Analista de Sistemas.',
            original_published_at=None))
        self.assertEqual(admit_record(self.repo, self.job(record)).outcome, 'admitted')
        workspace = json.loads(self.workspace(record)['payload'])
        self.assertEqual(workspace['authorization_quantity']['total'], 17)
        with self.repo.connection() as db:
            retained = json.loads(db.execute('SELECT payload FROM workspace_authorizations').fetchone()[0])
        self.assertEqual(retained['quantity'], workspace['authorization_quantity'])
        self.assertEqual(retained['identity_evidence']['record_revision'], 1)

    def test_rejected_authority_cannot_admit_previously_archived_record(self):
        self.prepare()
        record, = self.retain(self.record())
        job = self.job(record)
        entry = self.registry.get(self.source)
        entry['authority_status'] = 'rejected'
        self.registry.revise(entry, entry['revision'], 'revoked authority')
        with self.assertRaises(RouteChanged):
            admit_record(self.repo, job)

    def test_exact_document_field_inventories_and_schedules_one_shared_download(self):
        self.prepare()
        url = 'https://storage.example.net/shared/edital.pdf?sig=A&sig=B'
        first, second = self.retain(self.record(document_url=url), self.record('another', document_url=url))
        for record in (first, second):
            admit_record(self.repo, self.job(record))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM workspace_documents').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_fetch'").fetchone()[0], 1)
            resource = db.execute("SELECT l.url FROM linked_resources l JOIN ingestion_resource_state r ON r.resource_key=l.resource_key WHERE r.desired_fetch>0").fetchone()[0]
            self.assertEqual(resource, url)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0], 0)

    def test_admitted_container_without_a_document_proof_does_not_download_all_its_links(self):
        self.prepare()
        record, = self.retain(self.record())
        admit_record(self.repo, self.job(record))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM workspace_documents').fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_fetch'").fetchone()[0], 0)

    def test_inventory_failure_rolls_back_admission_and_job_acknowledgement(self):
        self.prepare()
        record, = self.retain(self.record(document_url='https://storage.example.net/edital.pdf'))
        job = self.job(record)
        with self.repo.connection() as db:
            # A missing database table reproduces an actual storage failure inside the transaction.
            db.execute('ALTER TABLE ingestion_resource_grants RENAME TO unavailable_grants')
        with self.assertRaises(Exception):
            admit_record(self.repo, job)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM workspace_record_links').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT state FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()[0], 'running')
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_fetch'").fetchone()[0], 0)

    def downloaded_record(self):
        record, = self.retain(self.record(document_url='https://publisher.example.org/journal/edital.pdf'))
        admit_record(self.repo, self.job(record))
        with self.repo.connection() as db:
            resource = db.execute('SELECT resource_key FROM ingestion_resource_grants LIMIT 1').fetchone()[0]
        from test_ingestion_gazette import edition_pdf
        body = edition_pdf([['Concurso publico Edital 01/2026', 'Instituto de Pesquisa']])
        digest = hashlib.sha256(body).hexdigest()
        archive = archive_response('owned_document', body, digest)
        record_version(self.repo, resource, {'url': record['document_url'], 'media_type': 'application/pdf', 'sha256': digest, 'archive_key': archive})
        admit_record(self.repo, self.job(record))
        return record, resource

    def test_independent_equivalent_proofs_do_not_increment_reconciliation_generation(self):
        self.prepare()
        first, resource = self.downloaded_record()
        second, = self.retain(self.record('another', document_url=first['document_url']))
        admit_record(self.repo, self.job(second))
        with self.repo.connection() as db:
            associations = db.execute('SELECT desired_generation FROM contest_resources WHERE resource_key=?', (resource,)).fetchall()
            self.assertEqual([row[0] for row in associations], [1])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_provenance').fetchone()[0], 2)
            db.execute('UPDATE ingestion_resource_grants SET active=0 WHERE record_key=?', (first['record_key'],))
        job = self.queue.claim(['ingestion_reconcile'])
        execution = begin_association(self.repo, job)
        complete_association(self.repo, job, execution['id'], {'verified': True})

    def test_cached_bytes_do_not_authorize_an_unproven_concurso(self):
        self.prepare()
        first, resource = self.downloaded_record()
        second, = self.retain(self.record('two', '02/2026'))
        admit_record(self.repo, self.job(second))
        target = self.workspace(second)['id']
        with self.repo.connection() as db:
            context = json.loads(db.execute('SELECT desired_input FROM contest_resources WHERE resource_key=?', (resource,)).fetchone()[0])['context']
        with self.assertRaisesRegex(ValueError, 'another concurso'):
            request_association(self.repo, target, resource, 'whole', context, {'source_id': self.source}, self.source)
        context['permission']['workspace_id'] = target
        association = request_association(self.repo, target, resource, 'whole', context, {'source_id': self.source}, self.source)
        job = self.queue.claim(['ingestion_reconcile'])
        if job['payload']['association_id'] != association:
            self.queue.finish(job)
            job = self.queue.claim(['ingestion_reconcile'])
        with self.assertRaisesRegex(RouteChanged, 'No current official ownership'):
            begin_association(self.repo, job)

    def test_authority_revoked_during_extraction_fences_fact_commit(self):
        self.prepare()
        self.downloaded_record()
        job = self.queue.claim(['ingestion_reconcile'])
        execution = begin_association(self.repo, job)
        entry = self.registry.get(self.source)
        entry['authority_status'] = 'rejected'
        self.registry.revise(entry, entry['revision'], 'revoked during extraction')
        with self.assertRaises(RouteChanged):
            complete_association(self.repo, job, execution['id'], {'salary': 10000})
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_applications').fetchone()[0], 0)

    def test_one_authorization_links_two_explicit_editions_without_merging_them(self):
        self.prepare(role='authorization')
        authorization, first, second, unrelated = self.retain(
            self.record('authorization', title='Portaria 009/2026. Fica autorizado concurso público para provimento de cargos.'),
            self.record(), self.record('two', '02/2026'), self.record('unrelated', '03/2026'))
        for record in (authorization, first, second, unrelated):
            admit_record(self.repo, self.job(record))
        for record, number, mention in ((first, '01', 'autorizado pela Portaria 9/2026'),
                                        (second, '02', 'autorizado pela Portaria 009/2026'),
                                        (unrelated, '03', 'observe-se a Portaria 9/2026')):
            workspace = json.loads(self.workspace(record)['payload'])
            document = {'url': record['url'], 'pages': [{'page': 1, 'text': f'Edital {number}/2026. Concurso publico {mention}.',
                                                       'validation': {'accepted': True}}]}
            with transaction(self.repo) as db:
                links = retain_authorization_links(db, workspace, document)
                self.assertEqual(len(links), 0 if record == unrelated else 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM authorization_editions').fetchone()[0], 2)
        self.assertNotEqual(self.workspace(first)['id'], self.workspace(second)['id'])
        self.assertNotIn('allocation_complete', json.loads(self.workspace(authorization)['payload']))

    def test_only_explicit_full_allocation_suppresses_the_standalone_authorization(self):
        self.prepare(role='authorization')
        authorization, edition = self.retain(
            self.record('authorization', title='Portaria 9/2026. Fica autorizado concurso público para provimento de cargos.'), self.record())
        for record in (authorization, edition):
            admit_record(self.repo, self.job(record))
        workspace = json.loads(self.workspace(edition)['payload'])
        base = 'Edital 01/2026. Concurso publico autorizado pela Portaria 9/2026. '
        for clause, expected in (('Este edital nao esgota a autorizacao.', False), ('Este edital esgota a autorizacao.', True)):
            document = {'url': edition['url'], 'pages': [{'page': 1, 'text': base + clause, 'validation': {'accepted': True}}]}
            with transaction(self.repo) as db:
                links = retain_authorization_links(db, workspace, document)
            self.assertEqual(links[0]['allocation_complete'], expected)
        self.assertTrue(json.loads(self.workspace(authorization)['payload'])['allocation_complete'])
        admit_record(self.repo, self.job(authorization))
        self.assertTrue(json.loads(self.workspace(authorization)['payload'])['allocation_complete'])
        revised = {'url': edition['url'], 'pages': [{'page': 1,
            'text': base + 'Este edital utiliza parcialmente a autorizacao.', 'validation': {'accepted': True}}]}
        with transaction(self.repo) as db:
            before = db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?',
                                (self.workspace(authorization)['id'],)).fetchone()[0]
            retain_authorization_links(db, workspace, revised)
        restored = json.loads(self.workspace(authorization)['payload'])
        self.assertFalse(restored['allocation_complete'])
        self.assertIsNone(restored['allocation_evidence'])
        with self.repo.connection() as db:
            self.assertGreater(db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?',
                (restored['id'],)).fetchone()[0], before)

    def test_owned_vacancy_totals_attach_to_order_without_declaring_full_allocation(self):
        self.prepare(role='authorization')
        authorization, edition = self.retain(
            self.record('authorization', title='Portaria 9/2026. Fica autorizado concurso público para provimento de cargos.',
                        excerpt='O concurso foi autorizado pela Portaria 9/2026. São 17 vagas para o cargo de Analista de Sistemas.'), self.record())
        for record in (authorization, edition):
            admit_record(self.repo, self.job(record))
        workspace = json.loads(self.workspace(edition)['payload'])
        table = {'source_url': edition['url'], 'document_sha256': 'a' * 64, 'total': 17,
                 'rows': [{'row': 1, 'role': 'Cargo 1: Analista de Sistemas - Especialidade: Redes', 'count': 17}]}
        document = {'url': edition['url'], 'sha256': 'a' * 64, 'allocation_tables': [table],
                    'pages': [{'page': 1, 'text': 'Edital 01/2026. Concurso publico autorizado pela Portaria 9/2026.',
                               'validation': {'accepted': True}}]}
        with transaction(self.repo) as db:
            links = retain_authorization_links(db, workspace, document)
            self.assertEqual(retain_authorization_links(db, {**workspace, 'institution_id': 'another-organization'}, document), [])
        self.assertEqual(links[0]['opening_vacancy_tables'], [table])
        self.assertEqual(links[0]['quantity_comparison'], {'state': 'equal', 'authorized': 17, 'allocated': 17})
        self.assertFalse(links[0]['allocation_complete'])
        self.assertNotIn('allocation_complete', json.loads(self.workspace(authorization)['payload']))
        claim = {'organization_id': workspace['institution_id'],
                 'quantity': {'reference': '9/2026', 'total': 17, 'role': 'analista de sistemas'}}
        with transaction(self.repo) as db:
            matched = retain_authorization_links(db, workspace, document, [claim])
        self.assertEqual(matched[0]['institution_claims'], [claim])
        self.assertEqual(matched[0]['quantity_comparison']['state'], 'equal')
        conflicting = {**claim, 'quantity': {**claim['quantity'], 'total': 18}}
        with transaction(self.repo) as db:
            matched = retain_authorization_links(db, workspace, document, [claim, conflicting])
        self.assertEqual(matched[0]['quantity_comparison']['reason'], 'conflicting_authorization_claims')
        self.assertFalse(matched[0]['allocation_complete'])
        document['allocation_tables'][0]['document_sha256'] = 'b' * 64
        with transaction(self.repo) as db, self.assertRaises(ValueError):
            retain_authorization_links(db, workspace, document)


class IngestionAdmissionTest(AdmissionAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class IngestionAdmissionPostgresTest(AdmissionAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository

    def test_busy_pool_defers_admission_without_consuming_attempt(self):
        from concurrent.futures import ThreadPoolExecutor, TimeoutError
        from app.ingestion_storage import lock_admission_pool
        from app.worker import process_job

        self.prepare()
        record = self.retain(self.record())[0]
        job = self.job(record)
        timed_out = False
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction(self.repo) as db:
                lock_admission_pool(db)
                running = pool.submit(process_job, self.repo, self.queue, job, '/unused/catalog.json')
                try:
                    outcome = running.result(timeout=3)
                except TimeoutError:
                    timed_out = True
            if timed_out:
                running.result(timeout=10)
        self.assertFalse(timed_out, 'Admission waited for the pool while holding source locks')
        self.assertEqual(outcome, 'deferred')
        queued = self.queue.get(job['job_key'])
        self.assertEqual((queued['state'], queued['attempts']), ('queued', 0))
        with self.repo.connection() as db:
            row = db.execute('SELECT workspace_id FROM discovery_records WHERE source_id=? AND record_key=?',
                             (self.source, record['record_key'])).fetchone()
            db.execute('UPDATE worker_jobs SET available_at=0 WHERE id=?', (job['id'],))
        self.assertIsNone(row['workspace_id'])
        retried = self.queue.claim(['ingestion_admission'])
        self.assertEqual(process_job(self.repo, self.queue, retried, '/unused/catalog.json'), 'admitted')
        self.assertIsNotNone(self.workspace(record)['id'])

    def test_record_first_and_pool_first_transactions_do_not_deadlock(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from app.ingestion_record_context import record_context, require_record_context
        from app.ingestion_routes import guard_routes
        from app.ingestion_storage import IngestionContention, lock_admission_pool, try_lock_admission_pool

        self.prepare()
        record = self.retain(self.record())[0]
        job = self.job(record)
        context = record_context(self.repo, job)
        record_locked, pool_locked = Event(), Event()

        def admission_order():
            try:
                with transaction(self.repo) as db:
                    guard_routes(db, job['kind'], job['payload'])
                    require_record_context(db, context)
                    record_locked.set()
                    if not pool_locked.wait(5):
                        raise AssertionError('Projection did not acquire the pool')
                    try_lock_admission_pool(db)
            except IngestionContention:
                return 'deferred'
            return 'unexpectedly admitted'

        def projection_order():
            if not record_locked.wait(5):
                raise AssertionError('Admission did not acquire the record')
            with transaction(self.repo) as db:
                lock_admission_pool(db)
                pool_locked.set()
                require_record_context(db, context)
            return 'projected'

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(admission_order)
            second = pool.submit(projection_order)
            self.assertEqual(first.result(timeout=10), 'deferred')
            self.assertEqual(second.result(timeout=10), 'projected')
