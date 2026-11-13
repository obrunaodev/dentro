"""Review-only reproduction: successful assertions demonstrate unsafe cache exposure."""
import json
from test_validation_requirement_loss import RequirementLossTest
from app.document_pipeline import stored_document
from app.pdf_refresh import refresh_pdf_text
from app.document_quality import POLICY_VERSION
from app.page_validation_readers import required_policy,MissingValidationRequirement
case=RequirementLossTest('test_owner_side_requirement_loss_blocks_every_shared_reader');case.setUp()
try:
    workspace,digest,association=case.corrupt_requirement()
    with case.repo.connection() as db:
        db.execute('INSERT INTO document_processing VALUES (?,?,?,?,?,?,?)',(digest,POLICY_VERSION,'validated',3,100,json.dumps({'policy_version':POLICY_VERSION,'accepted_pages':3,'total_pages':3}),0))
        try:required_policy(db,digest)
        except MissingValidationRequirement:blocked=True
        else:blocked=False
    stored=stored_document(case.repo,digest)
    document={'archive_key':'fixture/'+digest,'sha256':digest,'media_type':'application/pdf','pages':[]}
    refreshed=refresh_pdf_text(document,repo=case.repo)
    result={'trusted_reader_blocks':blocked,'stored_document_exposes_rejected_text':any(p['text']=='UNVERIFIED CACHE TEXT' for p in stored['pages']), 'refresh_exposes_rejected_text':any(p['text']=='UNVERIFIED CACHE TEXT' for p in refreshed['pages'])}
    assert all(result.values()),result
    with case.repo.connection() as db:
        policy=db.execute('SELECT policy_id FROM page_validation_decisions WHERE document_sha256=? LIMIT 1',(digest,)).fetchone()[0]
        db.execute('INSERT INTO page_validation_requirements VALUES (?,?)',(digest,policy))
        assert required_policy(db,digest)==policy
    from app.ingestion_workspace_text import owned_text_batch
    trusted=owned_text_batch(case.repo,workspace,association['id'])
    result['active_policy_trusted_reader_excludes_page_1']=all(p['page']!=1 for p in trusted['pages'])
    result['active_policy_stored_document_exposes_rejected_text']=any(p['text']=='UNVERIFIED CACHE TEXT' for p in stored_document(case.repo,digest)['pages'])
    assert all(result.values()),result
    print(json.dumps(result))
finally:case.doCleanups()
