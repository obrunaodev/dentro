"""Exercise the original edition with CPU-first candidates and explicit unresolved evidence."""
import os
from unittest.mock import patch
import test_official_source_qualification as sample
from official_source_qualification import OfficialQualificationReplay


class FullEditionReplay(OfficialQualificationReplay):
    def load_candidates(self):
        super().load_candidates()
        for values in self.candidates.values():
            values.sort(key=lambda item:('native','layout','ocr','vision').index(item[0]))

    def index_and_admit(self):
        super().index_and_admit()
        expected=self.manifest['ownership_evidence']['annex']['reference_page']
        assert self.parent['end']['page']==expected,'Opening act crossed its proven section boundary'

    def reconcile_and_read(self):
        super().reconcile_and_read()
        from original_ownership_acceptance import verify_original_ownership
        verify_original_ownership(self)
        from edition_invalidation_replay import verify_stale_closing
        verify_stale_closing(self)

    def validate_pages(self):
        super().validate_pages(range(1,self.manifest['edition']['physical_pages']+1),allow_unresolved=True)
        from backend_verification_receipt import inspect_backend_decisions
        self.receipt['backend_decisions']=inspect_backend_decisions(self)
        assert 65 in {proof['page'] for proof in self.receipt['backend_decisions']['positional_proofs']}
        self.step('backend_decision_ledger_verified',pages=len(self.receipt['backend_decisions']['pages']),
                  outcomes=self.receipt['backend_decisions']['outcomes'],positional_pages=[p['page'] for p in self.receipt['backend_decisions']['positional_proofs']])

    def run(self):
        result=super().run()
        from backend_verification_receipt import inspect_backend_decisions
        assert result['backend_decisions']==inspect_backend_decisions(self),'Final decisions changed after consultation checks'
        result['integrated_backend_verified']=True
        self.step('integrated_backend_gate_passed')
        return result


class FullEditionValidationTest(sample.OfficialQualificationTest):
    def test_original_source_uses_normal_workflow(self):
        with patch.object(sample,'OfficialQualificationReplay',FullEditionReplay):
            super().test_original_source_uses_normal_workflow()
