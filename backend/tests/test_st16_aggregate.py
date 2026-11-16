import importlib.util
import unittest
from pathlib import Path
spec=importlib.util.spec_from_file_location('aggregate',Path(__file__).resolve().parents[2] / 'tools/st16_aggregate.py')
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)

class AggregateTests(unittest.TestCase):
    def test_exact_object_and_toast_logs_and_exit_are_required(self):
        entry={'logged_name':'"dentro.public.example"','toast_logged_name':'"dentro.pg_toast.pg_toast_42"'}
        log='checking heap table "dentro.public.example"\nchecking heap table "dentro.pg_toast.pg_toast_42"\n'
        self.assertTrue(m.log_valid('table',[entry],0,log))
        self.assertFalse(m.log_valid('table',[entry],1,log))
        self.assertFalse(m.log_valid('table',[entry],0,log.splitlines()[0]))
        self.assertFalse(m.log_valid('index',[entry],0,log))

    def test_resume_identity_binds_prior_proof_and_stopped_clone(self):
        plan={'catalog_sha256':'catalog','system_identifier':'system'}
        identity={'catalog_sha256':'catalog','system_identifier':'system',
                  'prior_aggregate_sha256':'prior',
                  'control_sha256':'686e632eef934a883296cae0c357391984f455a7fd5740bdb10954b9f46acf19'}
        receipt={'identity_sha256':'receipt'}
        self.assertTrue(m.resume3_identity_valid(receipt,identity,plan,'receipt','prior'))
        self.assertFalse(m.resume3_identity_valid(receipt,identity,plan,'receipt','changed'))
        self.assertFalse(m.resume3_identity_valid(receipt,identity,plan,'changed','prior'))

if __name__=='__main__': unittest.main()
