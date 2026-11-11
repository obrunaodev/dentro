"""Inspect real current decisions and their worker provenance for the backend release gate."""
import hashlib
import json
import re
from collections import Counter
from app.document_quality import NUMBER
from app.page_validation_store import resolve_page_set,_decode_decimals
from app.page_validation_readers import required_policy
from app.positional_url_evidence import PROOF_VERSION
from app.ingestion_storage import identity


def inspect_backend_decisions(replay):
    digest=replay.edition['document']['sha256']
    total=replay.manifest['edition']['physical_pages']
    pages=[];positional=[]
    with replay.repo.connection() as db:
        assert required_policy(db,digest)==replay.policy,'Required validation policy changed'
        for first in range(1,total+1,16):
            selected=resolve_page_set(db,digest,replay.policy,list(range(first,min(first+16,total+1))))
            for number in range(first,min(first+16,total+1)):
                decision=selected.get(number)
                if decision is None:
                    pages.append({'page':number,'state':'missing','reason':'no_current_decision'})
                    continue
                worker=_verify_worker_decision(db,digest,replay.policy,number,decision)
                if decision['state']=='accepted' and decision['reason']=='url_continuation_verified':
                    _assert_positional_payload(digest,number,worker['candidate'],worker['native'],worker['result'])
                    positional.append({'page':number,'decision_id':decision['decision_id'],
                        'proof':worker['result']['url_continuation_proof'],'worker_evidence_id':worker['evidence_id']})
                pages.append({'page':number,**{key:decision[key] for key in
                    ('state','reason','stage','candidate_id','decision_id','policy_id')},
                    'worker_job_id':worker['job_id'],'worker_evidence_id':worker['evidence_id']})
    assert len(pages)==total
    return {'document_sha256':digest,'policy_id':replay.policy,'pages':pages,
        'outcomes':dict(Counter(page['state'] for page in pages)),'positional_proofs':positional}


def _verify_worker_decision(db,digest,policy,number,decision):
    row=db.execute('SELECT dependencies,result FROM page_validation_decisions WHERE id=?',(decision['decision_id'],)).fetchone()
    dependencies=json.loads(row['dependencies']);raw_result=json.loads(row['result'])
    native_id=next(dep['id'] for dep in dependencies if dep['role']=='native' and dep['kind']=='candidate')
    evidence_id=next(dep['id'] for dep in dependencies if dep['role']=='worker_evidence' and dep['kind']=='evidence')
    evidence=db.execute('SELECT * FROM page_validation_evidence WHERE id=?',(evidence_id,)).fetchone()
    assert evidence['document_sha256']==digest and evidence['page']==number and evidence['kind']=='cpu_validation'
    assert json.loads(evidence['payload'])==raw_result
    assert evidence_id==identity({'candidate':decision['candidate_id'],'policy':policy,'proposal':raw_result})
    result=_decode_decimals(raw_result)
    assert result['outcome']==decision['state'] and result['reason']==decision['reason']
    job=db.execute('''SELECT job.id,turn.process_receipt FROM page_validation_requests request
        JOIN worker_jobs job ON job.job_key='page-validation:' || request.id
        JOIN processing_turns turn ON turn.job_id=job.id WHERE request.candidate_id=? AND request.policy_id=?
        AND job.state='succeeded' AND turn.state='finished' AND turn.process_receipt IS NOT NULL
        ORDER BY turn.id LIMIT 1''',(decision['candidate_id'],policy)).fetchone()
    assert job is not None,'Decision has no completed supervised worker'
    process=json.loads(job['process_receipt'])
    assert process['confirmed_exit'] is True and process['reason']=='finished' and process['returncode']==0
    candidate=json.loads(db.execute('SELECT payload FROM page_validation_candidates WHERE id=?',(decision['candidate_id'],)).fetchone()[0])
    native=json.loads(db.execute('SELECT payload FROM page_validation_candidates WHERE id=?',(native_id,)).fetchone()[0])
    return {'candidate':candidate,'native':native,'result':result,'evidence_id':evidence_id,'job_id':job['id']}


def _assert_positional_payload(digest,number,candidate,native,result):
    assert 'url_continuation_proof' not in candidate,'Candidate copied acceptance proof into the input'
    proof=result['url_continuation_proof']
    assert proof['version']==PROOF_VERSION and proof['digest']==digest and proof['page']==number
    assert proof['candidate_sha256']==hashlib.sha256(candidate['text'].encode()).hexdigest()
    assert proof['native_sha256']==hashlib.sha256(native['text'].encode()).hexdigest()
    missing=Counter(NUMBER.findall(native['text']))-Counter(NUMBER.findall(candidate['text']))
    assert missing and sorted(missing)==proof['missing_numbers']
    assert result['verification']['accepted'] is True and isinstance(result['independent_ocr']['text'],str)
    assert result['independent_ocr']['text'].strip()
    for field in ('coordinates_sha256','secondary_sha256','prefix_sha256','continuation_sha256'):
        assert re.fullmatch('[a-f0-9]{64}',proof[field])
    for field in ('prefix_bounds','continuation_bounds'):
        bounds=proof[field]
        assert len(bounds)==4 and all(type(value) in (int,float) for value in bounds)
        assert bounds[0]<bounds[2] and bounds[1]<bounds[3]
