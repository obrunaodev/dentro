"""Isolated PostgreSQL, S3 and CPU review tests with synthetic dispatch/correction data."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from uuid import uuid4

from rebuild.evidence.cli import eligible
from rebuild.evidence.store import promote
from rebuild.extraction.cli import storage
from rebuild.extraction.queue import enroll, StaleWork
from rebuild.extraction.worker import work_one
from rebuild.core.encoding import digest, canonical
from rebuild.listings.routes import register, revoke
from rebuild.institutions.sync import connect
from rebuild.listings.runner import run
from rebuild.migrations.migrate import apply, load_migrations
from rebuild.native.test_images import synthetic_mixed
from rebuild.native.test_pixel_vision import PINS
from rebuild.publishers.publisher import qualify, extract_page
from rebuild.repair.header_store import qualify_headers, review_boundary, revoke_boundary
from rebuild.repair.mixed import recover_region
from rebuild.repair.mixed_read import read_region
from rebuild.repair.test_scan_runtime import native_run, REPO
from rebuild.repair.test_header_runtime import retained_run, split_pdf, synthetic_layout
from rebuild.repair.test_vision_dispatch import gateway
from rebuild.repair.test_vision_runtime import literal
from rebuild.repair.vision_dispatch import work
from rebuild.repair.vision_gateway import GuardedPixelVisionProvider
from rebuild.repair.vision_review import open_case, review_case, read_case, case_history
from rebuild.repair.vision_review_evidence import _correction_targets
from rebuild.repair.vision_store import assess_gap, request_pixel


CLAIMS = [{'claim_id': 'registration.deadline', 'label': ['PRAZO', 'DE', 'INSCRIÇÃO']}]
ACTOR = 'isolated-test-operator'
PROCESS = '12345.123456/2026-12'
OLD = 'EDITAL Nº 123/2026'
NEW = 'RETIFICAÇÃO Nº 456/2026'


def _pdf(lines):
    text = ' '.join(f'BT /F1 9 Tf 30 {750 - i * 25} Td ({line}) Tj ET' for i, line in enumerate(lines)).encode('cp1252')
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 800 800] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>',
               b'<< /Length ' + str(len(text)).encode() + b' >>\nstream\n' + text + b'\nendstream',
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>']
    raw, offsets = b'%PDF-1.4\n% explicit synthetic D4-C ' + uuid4().hex.encode() + b'\n', []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(raw))
        raw += f'{index} 0 obj\n'.encode() + body + b'\nendobj\n'
    xref = len(raw)
    raw += b'xref\n0 6\n0000000000 65535 f \n' + b''.join(f'{offset:010} 00000 n \n'.encode() for offset in offsets)
    return raw + f'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()


def _admitted(connection, store, label, act, day, clause):
    policy = json.loads((REPO/'rebuild/publishers/tribunal_policy.json').read_text())
    rel, reader = policy['relationship'], policy['reader']
    publication = f'2026-07-{day:02d}'
    heading_date = f'{day} DE JULHO DE 2026'
    # The first line is the exact span under review. The dated issuer caption separately anchors C2.
    heading = f'{act} DE {heading_date}'
    raw = _pdf([clause, heading, reader['issuing_authority'], 'Seção 3', heading_date])
    source = 'd4c-test-' + label + '-' + uuid4().hex
    publisher = 'd4c-reviewed-fixture-' + label + '-' + uuid4().hex
    url = f'https://pesquisa.in.gov.br/isolated-d4c/{source}?data={day:02d}%2F07%2F2026&pagina=1'
    reader.update(act_identifier=act, act_date=publication, publication_date=publication, page=1, page_digest=digest(raw),
                  required_text=[heading, reader['issuing_authority']], publication_assertion=heading_date, source_url=url)
    rel.update(publisher_key=publisher, effective_from=publication, effective_until=publication,
               authority_evidence={'source_urls': [url], 'basis': 'Synthetic isolated fixture only'})
    proof = qualify(connection, policy, raw, extract_page(raw))
    inputs = {'adapter': 'qualified-direct-pdf-v1', 'revision': 1, 'pages': [url],
              'direct': {'qualification_id': proof['qualification_id'], 'policy': policy}}
    authority = {'authority_url': rel['publisher_url'], 'scope': 'Synthetic isolated correction fixture',
                 'link_text': 'Synthetic isolated correction fixture', 'effective_from': publication,
                 'effective_until': publication, 'adapter': inputs['adapter']}
    register(connection, source, 'exact-page', authority, inputs)

    def fetched(requested, allowed, deadline, *, max_bytes):
        if requested != url or allowed != [url]:
            raise AssertionError('Synthetic correction attempted a different publisher page')
        return {'requested_url': url, 'url': url, 'hops': [{'url': url, 'status': 200}], 'content_type': 'application/pdf',
                'sha256': digest(raw), 'raw': raw, 'retrieved_at': datetime.now(timezone.utc).isoformat()}

    run(connection, source, 'exact-page', inputs, route_generation=1, fetcher=fetched)
    selection = eligible(connection, source, 'exact-page', 1)[0]
    promote(connection, store, source, 'exact-page', *selection)
    enrolled = enroll(connection, store, source, 'exact-page', *selection, digest(raw))
    run_id = enrolled['run_id']
    result = work_one(connection, store, run_id, page=1)
    if result['status'] != 'checkpointed':
        raise AssertionError(result)
    return source, run_id


class ReviewScopePolicyTests(unittest.TestCase):
    def test_wrong_process_scope_and_empty_replacement_fail(self):
        label = CLAIMS[0]['label']
        original = OLD.split() + ['PROCESSO', 'Nº', PROCESS] + label
        clause = NEW.split() + ['RETIFICA-SE'] + OLD.split() + ['NO', 'PROCESSO', 'Nº', PROCESS, 'QUANTO', 'A'] + label + ['PARA']
        correct = clause + ['23/07/2026']
        self.assertEqual(_correction_targets((original, correct), OLD, NEW, PROCESS, label), digest(canonical(['23/07/2026'])))
        for invalid in (clause, [word if word != PROCESS else '12345.123456/2026-13' for word in correct],
                        [word if word != 'INSCRIÇÃO' else 'RECURSO' for word in correct]):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'Exact reviewed act'):
                _correction_targets((original, invalid), OLD, NEW, PROCESS, label)
        for replacement in (['A', 'DEFINIR'], ['30/02/2026'], ['22/07/2026', '23/07/2026']):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                _correction_targets((original, clause + replacement), OLD, NEW, PROCESS, label)


class ReviewRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.connection, cls.storage = connect(), storage()
        apply(cls.connection, 'iaia', load_migrations(REPO/'rebuild/migrations/iaia'))

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()

    def mixed_intent(self, raw, provider):
        own = self.connection
        _, run_id, _ = native_run(own, self.storage, raw)
        region = recover_region(own, self.storage, run_id, 1, 'image', (80, 380, 470, 460), placement=0)
        observation = read_region(own, run_id, 1, region['region_id'])
        self.assertIn('2468', [word['text'] for word in observation['items']])
        self.assertFalse(observation['literal_verified'])
        gap = literal(region['candidate_id'], 0, 2, region['region_id'])
        assessment = assess_gap(own, run_id, 1, gap)
        self.assertEqual(assessment['state'], 'literal_unresolved')
        return request_pixel(own, assessment['assessment_id'], provider=provider)

    def test_mixed_bitmap_wait_and_transcribed_candidate_review_through_alias(self):
        own = self.connection
        raw = synthetic_mixed() + b'\n% synthetic D4-C literal ' + uuid4().hex.encode() + b'\n'
        claims = [{'claim_id': 'recovery.reference', 'label': ['RECOVERY']}]
        with gateway(admission='busy') as (url, server):
            provider = GuardedPixelVisionProvider(url, PINS, admitted=True)
            intent = self.mixed_intent(raw, provider)
            waiting = work(own, self.storage, intent['intent_id'], provider=provider)
            self.assertEqual((waiting['status'], waiting['lifetime_attempts']), ('waiting', 0))
            wait_token = server.admissions[0]['binding']['lease_token']
            with self.assertRaisesRegex(ValueError, 'charged dispatch attempt'):
                open_case(own, intent['assessment_id'], claims, ACTOR, 'Busy alone',
                          intent_id=intent['intent_id'], lease_token=wait_token)
            own.execute('''UPDATE public.dentro_iaia_vision_dispatch_record SET retry_at=clock_timestamp()
                WHERE lease_token=%s''', (wait_token,))
            server.admission, server.transcript = 'admitted', 'RECOVERY 2469'
            published = work(own, self.storage, intent['intent_id'], provider=provider)
            self.assertEqual((published['outcome'], published['lifetime_attempts']), ('transcribed', 1))
            alias = self.mixed_intent(raw, provider)
            self.assertNotEqual(alias['intent_id'], intent['intent_id'])
            with connect() as restarted:
                cached = work(restarted, self.storage, alias['intent_id'], provider=provider)
            self.assertEqual((cached['status'], cached['candidate_id']), ('cached', published['candidate_id']))
            self.assertEqual((len(server.admissions), len(server.chats)), (2, 1))
        alias_assessment, token = alias['assessment_id'], published['dispatch_token']
        refs = {'intent_id': alias['intent_id'], 'lease_token': token}
        opened = open_case(own, alias_assessment, claims, ACTOR, 'Disputed recovery reference', **refs)
        receipt = opened['event']['attempt']
        self.assertEqual((receipt['candidate_id'], receipt['dispatch_intent_id'], receipt['intent_id']),
                         (published['candidate_id'], intent['intent_id'], alias['intent_id']))
        self.assertTrue(read_case(own, opened['case_id'])['evidence_current'])
        with self.assertRaisesRegex(StaleWork, 'revision changed'):
            review_case(own, opened['case_id'], 2, 'reject', alias_assessment, ACTOR, 'Stale operator', **refs)
        rejected = review_case(own, opened['case_id'], 1, 'reject', alias_assessment, ACTOR, 'Candidate disagrees with crop', **refs)
        self.assertEqual((rejected['revision'], rejected['event']['state'], rejected['event']['action']), (2, 'open', 'reject'))
        replay = open_case(own, intent['assessment_id'], claims, ACTOR, 'Duplicate same physical case',
                           intent_id=intent['intent_id'], lease_token=token)
        self.assertEqual((replay['case_id'], replay['new_case']), (opened['case_id'], False))
        history = case_history(own, opened['case_id'], limit=1)
        self.assertEqual((len(history['events']), history['next_cursor']), (1, 1))
        self.assertEqual(case_history(own, opened['case_id'], after=1)['events'][0]['event']['action'], 'reject')
        result = subprocess.check_output([sys.executable, '-m', 'rebuild.repair.vision_review_cli', 'read',
                                          '--case', opened['case_id']], timeout=20)
        self.assertEqual(json.loads(result)['event']['action'], 'reject')
        self.assertFalse(rejected['fact_approval'])
        candidate = own.execute('''SELECT candidate->>'transcript' FROM public.dentro_iaia_pixel_verification_candidate
            WHERE candidate_id=%s''', (published['candidate_id'],)).fetchone()
        self.assertEqual(candidate, ('RECOVERY 2469',))
        self.assertIsNone(own.execute('''SELECT 1 FROM public.dentro_iaia_pixel_span_decision
            WHERE verification_candidate_id=%s''', (published['candidate_id'],)).fetchone())

    def test_later_distinct_reviewed_correction_and_revocation_leave_history(self):
        own = self.connection
        clause = f'{OLD} PROCESSO Nº {PROCESS} PRAZO DE INSCRIÇÃO'
        correction = f'{NEW} RETIFICA-SE {OLD} NO PROCESSO Nº {PROCESS} QUANTO A PRAZO DE INSCRIÇÃO PARA 23/07/2026'
        _, old_run = _admitted(own, self.storage, 'old', OLD, 14, clause)
        new_source, new_run = _admitted(own, self.storage, 'new', NEW, 15, correction)
        held = recover_region(own, self.storage, old_run, 1, 'image', (20., 20., 700., 85.), placement=0)
        self.assertEqual(held['status'], 'held')
        gap = {'kind': 'mixed_failure', 'region_id': held['region_id']}
        assessed = assess_gap(own, old_run, 1, gap)['assessment_id']
        opened = open_case(own, assessed, CLAIMS, ACTOR, 'Original scope needs review')
        reference = {'run_id': new_run, 'process': PROCESS, 'original_span': [1, 0, len(clause.split())],
                     'correction_span': [1, 0, len(correction.split())]}
        second = recover_region(own, self.storage, old_run, 1, 'image', (20., 100., 700., 160.), placement=0)
        second_assessment = assess_gap(own, old_run, 1, {'kind': 'mixed_failure', 'region_id': second['region_id']})['assessment_id']
        multiple = CLAIMS + [{'claim_id': 'registration.fee', 'label': ['TAXA', 'DE', 'INSCRIÇÃO']}]
        several = open_case(own, second_assessment, multiple, ACTOR, 'Multiple affected claims require proof')
        with self.assertRaisesRegex(ValueError, 'Single affected claim'):
            review_case(own, several['case_id'], 1, 'resolve', second_assessment, ACTOR, 'Only deadline covered', correction=reference)
        self.assertEqual(read_case(own, several['case_id'])['event']['state'], 'open')
        with self.assertRaisesRegex(ValueError, 'Exact reviewed act'):
            review_case(own, opened['case_id'], 1, 'resolve', assessed, ACTOR, 'Incorrect process',
                        correction={**reference, 'process': '12345.123456/2026-13'})
        result = review_case(own, opened['case_id'], 1, 'resolve', assessed, ACTOR, 'Separate dated official correction', correction=reference)
        proof = result['event']['correction']
        self.assertEqual((result['revision'], result['event']['state']), (2, 'resolved'))
        self.assertNotEqual(proof['original_publication'], proof['correction_publication'])
        self.assertNotEqual(proof['original']['document_sha256'], proof['correction']['document_sha256'])
        self.assertFalse(result['fact_approval'])
        self.assertTrue(read_case(own, opened['case_id'])['evidence_current'])
        revoke(own, new_source, 'exact-page', 1, 'Synthetic correction-source revocation')
        self.assertFalse(read_case(own, opened['case_id'])['evidence_current'])
        reopened = review_case(own, opened['case_id'], 2, 'reopen', assessed, ACTOR, 'Correction source withdrawn')
        self.assertEqual((reopened['revision'], reopened['event']['state']), (3, 'open'))
        second_clause = correction.replace('23/07/2026', '24/07/2026')
        _, later_run = _admitted(own, self.storage, 'later', NEW, 16, second_clause)
        resolved = review_case(own, opened['case_id'], 3, 'resolve', assessed, ACTOR, 'Newer distinct official correction',
                               correction={**reference, 'run_id': later_run})
        date = resolved['event']['correction']['correction_publication_date']
        self.assertEqual((resolved['revision'], date), (4, '2026-07-16'))
        self.assertEqual([item['event']['action'] for item in case_history(own, opened['case_id'])['events']],
                         ['opened', 'resolve', 'reopen', 'resolve'])

    def test_header_only_resolves_from_exact_active_d3_review_and_reopens_after_withdrawal(self):
        own = self.connection
        models = Path(os.environ['LAYOUT_MODELS_ROOT'])
        manifest = json.loads(Path(os.environ['LAYOUT_MODELS_MANIFEST']).read_bytes())
        _, run_id, _, _ = retained_run(own, self.storage, split_pdf(), 'd4c-reviewed-header', [1, 2])

        def layout_fixture(raw, page, **settings):
            return synthetic_layout(own, run_id, page, settings['models_manifest'])

        header = qualify_headers(own, self.storage, run_id, 1, models_root=models, models_manifest=manifest,
                                 mode='split_fragment', fragment_cells=[1, 1], converter=layout_fixture)
        gap = {'kind': 'header', 'header_id': header['header_id']}
        first = assess_gap(own, run_id, 1, gap)['assessment_id']
        second = assess_gap(own, run_id, 2, gap)['assessment_id']
        claim = [{'claim_id': 'header.continuity', 'label': ['CONTINUIDADE', 'DO', 'CABEÇALHO']}]
        case = open_case(own, first, claim, ACTOR, 'Possible page split')
        self.assertEqual(open_case(own, second, claim, ACTOR, 'Same split seen from the adjacent page')['case_id'], case['case_id'])
        with self.assertRaisesRegex(ValueError, 'Active exact reviewed header'):
            review_case(own, case['case_id'], 1, 'resolve', first, ACTOR, 'Automatic correspondence only')
        review = {'kind': 'reviewed_split_header_boundary', 'reviewer': ACTOR,
                  'reason': 'Explicit reviewed continuity in synthetic fixture', 'binding': header['review_binding']}
        review_boundary(own, run_id, header['header_id'], review)
        done = review_case(own, case['case_id'], 1, 'resolve', first, ACTOR, 'Active bounded D3 continuity')
        self.assertEqual(done['event']['header_continuity']['header_id'], header['header_id'])
        self.assertFalse(done['fact_approval'])
        revoke_boundary(own, header['header_id'], 'Synthetic reviewed continuity withdrawn')
        self.assertFalse(read_case(own, case['case_id'])['evidence_current'])
        self.assertEqual(review_case(own, case['case_id'], 2, 'reopen', first, ACTOR, 'Boundary withdrawal')['revision'], 3)
