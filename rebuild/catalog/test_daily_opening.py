"""Verify exact daily historical openings using real Poppler geometry and PostgreSQL."""

from copy import deepcopy
import json
import os
from pathlib import Path
from unittest import TestCase, skipUnless

from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import connect
from rebuild.native.adapter import extract_page
from rebuild.catalog.act_evidence import read_native_window
from rebuild.catalog.act_identity_store import _source_configuration
from rebuild.catalog.act_scope import DAILY_REFERENCE_ACTOR
from rebuild.catalog.daily_opening import _Hold, _assign, _retain_scopes, _validated_scopes, progress, run_once
from rebuild.catalog.official_publisher import enqueue_initial_official_reference


_ROOT = Path(__file__).resolve().parents[2]
_PDF = _ROOT/'docs/verification/dentro-rebuild/evidence/c41-event-route/diary-opening.bin'
_POLICY = Path(__file__).with_name('trf6_offering_policy.json')


def _document():
    pdf = _PDF.read_bytes()
    policy = json.loads(_POLICY.read_bytes())
    native = extract_page(pdf,1)
    identity = digest(canonical(native))
    snapshot = {'source':{'source_key':'test-source','run_id':'a'*64,'origin_id':'b'*64,
                          'receipt_binding':'c'*64,'document_digest':digest(pdf)},
                'page_count':native['page_count'],'native_policy_revision':1,
                'pages':[{'page':1,'state':'native_evidence','candidate_id':identity,'decision_id':'d'*64,
                          'decision_digest':'e'*64,'words':native['words']}]}
    return snapshot,{'qualification_id':'f'*64,'policy':policy}


class PhysicalOpeningTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snapshot,cls.direct = _document()

    def test_real_opening_and_role_use_the_original_complete_physical_ranges(self):
        opening,role = _validated_scopes(self.snapshot,self.direct)
        self.assertEqual([(fragment.start,fragment.stop) for locators,_ in (opening,role)
                          for fragment in locators.fragments],[(910,1094),(1472,1485)])

    def test_replacement_and_ambiguous_role_policies_are_held(self):
        changes = (
            (['CARGO 2: ANALISTA JUDICIÁRIO - ÁREA: APOIO ESPECIALIZADO - ESPECIALIDADE: ANÁLISE'],
             'complete_role_heading_unproven'),
            (['CARGO 2: ANALISTA JUDICIÁRIO - ÁREA: APOIO ESPECIALIZADO - ESPECIALIDADE: ANÁLISE DE DADOS',
              'CARGO 3: ANALISTA JUDICIÁRIO - ÁREA: APOIO ESPECIALIZADO - ESPECIALIDADE: CONTABILIDADE'],
             'exact_role_policy_unavailable'),
        )
        for roles,reason in changes:
            with self.subTest(reason=reason):
                direct = deepcopy(self.direct)
                reader = direct['policy']['reader']
                reader['required_text'] = [*reader['required_text'][:3],*roles]
                with self.assertRaisesRegex(_Hold,reason):
                    _validated_scopes(self.snapshot,direct)

    def test_same_source_page_with_later_act_body_cannot_use_the_role(self):
        snapshot = deepcopy(self.snapshot)
        page, = snapshot['pages']
        page['words'][950]['text'] = 'RETIFICAÇÃO'
        with self.assertRaisesRegex(_Hold,'opening_declaration_unproven'):
            _validated_scopes(snapshot,self.direct)

    def test_repeated_physical_role_is_ambiguous(self):
        snapshot = deepcopy(self.snapshot)
        page, = snapshot['pages']
        duplicate = page['words'][1472:1485]
        y = max(word['bbox'][3] for word in page['words'])+10
        offset = len(page['words'])
        page['words'].extend({**word,'order':offset+index,'bbox':[word['bbox'][0],y,word['bbox'][2],y+5]}
                             for index,word in enumerate(duplicate))
        with self.assertRaisesRegex(_Hold,'complete_role_heading_unproven'):
            _validated_scopes(snapshot,self.direct)


_TEST_PUBLICATION = os.environ.get('DENTRO_DAILY_OPENING_TEST_PUBLICATION')


@skipUnless(_TEST_PUBLICATION,'Isolated daily opening qualified fixture required')
class DailyOpeningTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.connection = connect()
        cls.addClassCleanup(cls.connection.close)
        row = cls.connection.execute('''SELECT native_run_id,origin_id FROM public.dentro_iaia_daily_dou_intake
            WHERE publication_id=%s AND state='qualified' AND conflict_at IS NULL''',(_TEST_PUBLICATION,)).fetchone()
        if row is None:
            raise AssertionError('The isolated test needs a nonconflicting D1/D2-qualified DOU intake')
        cls.binding = {'publication_id':_TEST_PUBLICATION,'run_id':row[0],'origin_id':row[1]}

    def _counts(self):
        return self.connection.execute('''SELECT
            (SELECT count(*) FROM public.dentro_iaia_act_scope WHERE reviewer=%s),
            (SELECT count(*) FROM public.dentro_iaia_official_outbox),
            (SELECT COALESCE(max(allocated),0) FROM public.dentro_iaia_transfer_lane WHERE stream='iaia-events')''',
            (DAILY_REFERENCE_ACTOR,)).fetchone()

    def test_conflicting_intake_holds_the_existing_publisher_after_typed_assignment(self):
        run_id,origin_id = self.binding['run_id'],self.binding['origin_id']
        direct = _source_configuration(self.connection,run_id)
        window = read_native_window(self.connection,run_id,origin_id,limit=1)
        scopes = _validated_scopes(window,direct)
        opening,role = _retain_scopes(self.connection,(_TEST_PUBLICATION,run_id,origin_id),
                                      scopes,direct['qualification_id'])
        proofs = self.connection.execute('''SELECT proof_id,run_id,origin_id,reviewer
            FROM public.dentro_iaia_act_scope WHERE proof_id IN (%s,%s)''',(opening,role)).fetchall()
        self.assertCountEqual(proofs,[(proof,run_id,origin_id,DAILY_REFERENCE_ACTOR) for proof in (opening,role)])
        contest = _assign(self.connection,opening,role)
        prior = self._counts()
        # Model a changed daily listing after typed assignment and before the reference worker queues it.
        written, = self.connection.execute('''UPDATE public.dentro_iaia_daily_dou_intake
            SET conflict_at=clock_timestamp() WHERE publication_id=%s AND conflict_at IS NULL
            RETURNING conflict_at''',(_TEST_PUBLICATION,)).fetchone()
        try:
            blocked = enqueue_initial_official_reference(self.connection,contest,opening,role)
            self.assertEqual(blocked['reason'],'daily_intake_unavailable')
            self.assertEqual(self._counts(),prior)
        finally:
            self.connection.execute('''UPDATE public.dentro_iaia_daily_dou_intake
                SET conflict_at=NULL WHERE publication_id=%s AND conflict_at=%s''',(_TEST_PUBLICATION,written))

    def test_recovery_after_enqueue_replays_original_reference_and_records_the_ledger(self):
        first = progress(self.connection,**self.binding)
        self.assertEqual(first['status'],'revision_queued',first)
        persisted = self._counts()
        # An exit after enqueue can leave a valid envelope ahead of the intake's catalog outcome.
        self.connection.execute('''UPDATE public.dentro_iaia_daily_dou_intake
            SET catalog_status=NULL,catalog_sequence=NULL,catalog_checked_at=NULL,catalog_reason=NULL
            WHERE publication_id=%s''',(_TEST_PUBLICATION,))
        with connect() as restarted:
            attempted = run_once(restarted,limit=32)
        row = next(result for result in attempted['intakes'] if result['publication_id']==_TEST_PUBLICATION)
        self.assertEqual(row,{'publication_id':_TEST_PUBLICATION,**first})
        self.assertEqual(self._counts(),persisted)
        envelope, = self.connection.execute('SELECT envelope FROM public.dentro_iaia_official_outbox WHERE sequence=%s',
                                            (row['sequence'],)).fetchone()
        self.assertEqual(envelope['message_id'],row['message_id'])
        self.assertEqual(envelope['payload']['view']['tier'],'historical_reference')
        self.assertFalse(envelope['payload']['view']['selection_eligible'])
        ledger = self.connection.execute('''SELECT catalog_status,catalog_sequence FROM public.dentro_iaia_daily_dou_intake
            WHERE publication_id=%s''',(_TEST_PUBLICATION,)).fetchone()
        self.assertEqual(ledger,('revision_queued',row['sequence']))

    def test_unqualified_intake_does_not_create_scopes_or_a_sequence(self):
        prior = self._counts()
        binding = {**self.binding,'publication_id':'0'*20}
        self.assertEqual(progress(self.connection,**binding),
                         {'status':'held','stage':'native_scope','reason':'daily_intake_unavailable'})
        self.assertEqual(self._counts(),prior)
