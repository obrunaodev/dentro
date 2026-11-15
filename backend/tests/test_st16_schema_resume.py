import copy,importlib.util,unittest
from pathlib import Path
from unittest.mock import patch
spec=importlib.util.spec_from_file_location('schema',Path(__file__).resolve().parents[2] / 'tools/st16_schema_resume.py'); m=importlib.util.module_from_spec(spec)
with patch.dict('os.environ', {'ST16_DATABASE_URL':'host=/socket dbname=dentro','ST16_SCHEMA_DEADLINE':'1794784320'}):
    spec.loader.exec_module(m)
class ProofTests(unittest.TestCase):
    def setUp(self):
        identity={'system_identifier':m.EXPECTED,'manifest_sha256':'m'}
        self.aggregate={'identity':m.EXPECTED,'manifest_sha256':'m','integrity':{'complete':True}}
        self.baseline={**identity,'tables':{**{f't{i}':{'fingerprint':{}} for i in range(171)},'source_observations':{}},'observation_origins':{'rows':3,'missing_runs':0}}
        self.ranges={**identity,'complete':True,'bounds':{'count':3},'origin':{'missing_runs':0}}
        self.inventory={'complete':True,'manifest_sha256':'m'}
        self.checksums={**identity,'exit':0}; self.private={**identity,'complete':True}; self.noop={**identity,'complete':True,'missing_singletons':{name:False for name in ('workspace_scan','catalog_state','extraction_scan','ingestion_hierarchy_publication_state','ingestion_inspection_policy','ingestion_history_dispatch','ingestion_processing_policy','ingestion_dispatch_state')},'missing_enrollments':0}
    def errors(self): return m.proof_errors(self.aggregate,self.baseline,self.ranges,self.inventory,self.checksums,self.private,self.noop,'m',300)
    def test_accepts_only_all_complete_identity_bound_proofs(self):
        self.assertEqual(self.errors(),[])
        for obj,key,value in ((self.aggregate['integrity'],'complete',False),(self.ranges,'complete',False),(self.noop,'complete',False),(self.private,'system_identifier','wrong'),(self.baseline['observation_origins'],'missing_runs',1)):
            old=copy.deepcopy(obj[key]); obj[key]=value
            self.assertTrue(self.errors()); obj[key]=old
        self.assertTrue(m.proof_errors(self.aggregate,self.baseline,self.ranges,self.inventory,self.checksums,self.private,self.noop,'m',239))

if __name__=='__main__': unittest.main()
