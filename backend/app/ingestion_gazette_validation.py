"""Bind gazette page checkpoints and act boundaries to selected validation decisions."""
import hashlib

from .ingestion_routes import RouteChanged
from .ingestion_storage import encode
from .page_validation_readers import required_policy
from .page_validation_store import resolve_page_set


def require_act_pages(db, digest, evidence):
    """Reject stale or unpinned act evidence without changing its issuer or owned boundaries."""
    if (not isinstance(evidence,dict) or len(evidence)>10000
            or any(not isinstance(key,str) or not key.isdecimal() or str(int(key))!=key
                   or not 1<=int(key)<=10000 or not isinstance(value,dict)
                   or value.get('stage') not in ('native','layout','ocr','vision')
                   or not isinstance(value.get('text_sha256'),str) or len(value['text_sha256'])!=64
                   for key,value in evidence.items())):
        raise ValueError('Invalid act page evidence')
    policy=required_policy(db,digest)
    if policy is None:
        if any('decision_id' in value for value in evidence.values()):
            raise RouteChanged('Act validation policy is no longer required')
        return
    if not evidence:
        raise RouteChanged('Act has no selected page evidence')
    # Legacy locators keep their boundary proof; quality still requires a live selected decision.
    numbers=sorted(int(number) for number in evidence)
    for offset in range(0,len(numbers),16):
        decisions=resolve_page_set(db,digest,policy,numbers[offset:offset+16])
        for number in numbers[offset:offset+16]:
            proof=evidence[str(number)]
            decision=decisions.get(number)
            if (decision is None or decision['state']!='accepted'
                    or proof.get('stage')!=decision['stage']
                    or ('decision_id' in proof and any(proof.get(key)!=decision[key] for key in ('candidate_id','decision_id','policy_id')))
                    or proof['text_sha256']!=hashlib.sha256(decision['candidate']['text'].encode()).hexdigest()):
                raise RouteChanged('Act pages require validation requalification')


def pin_gazette_batch(db, index, edition, batch):
    """Check the reader snapshot again and retain exact accepted page decisions atomically."""
    if (not isinstance(edition,dict) or not isinstance(batch,dict)
            or not isinstance(batch.get('pages'),list) or len(batch['pages'])>8
            or any(not isinstance(page,dict) or type(page.get('page')) is not int
                   or not 1<=page['page']<=10000 for page in batch['pages'])):
        raise ValueError('Invalid gazette validation batch')
    digest=edition['document']['sha256']
    policy=required_policy(db,digest)
    if policy!=batch.get('validation_policy_id'):
        raise RouteChanged('Gazette validation policy changed before checkpoint')
    if policy is None:
        return set()
    pinned=set()
    pages=batch['pages']
    decisions=resolve_page_set(db,digest,policy,[page['page'] for page in pages]) if pages else {}
    for page in pages:
        decision=decisions.get(page['page'])
        accepted=decision is not None and decision['state']=='accepted'
        if page['validation']['accepted']!=accepted:
            raise RouteChanged('Gazette validation decision changed before checkpoint')
        if not accepted:
            continue
        if (any(page['validation'].get(key)!=decision[key] for key in ('candidate_id','decision_id','policy_id'))
                or page['text']!=decision['candidate']['text'] or page.get('_page_stage')!=decision['stage']):
            raise RouteChanged('Gazette selected text changed before checkpoint')
        db.execute('''INSERT INTO gazette_page_validation_refs VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(index_id,generation,page) DO UPDATE SET document_sha256=excluded.document_sha256,
            policy_id=excluded.policy_id,candidate_id=excluded.candidate_id,decision_id=excluded.decision_id''',
            (index['id'],edition['generation'],page['page'],digest,policy,decision['candidate_id'],decision['decision_id']))
        pinned.add(page['page'])
    return pinned


def indexed_valid_pages(db, index, edition):
    """Count only indexed references still selected under the document's required policy."""
    policy=required_policy(db,edition['document']['sha256'])
    if policy is None:
        return db.execute('SELECT COUNT(*) FROM gazette_index_pages WHERE index_id=? AND accepted=1',(index['id'],)).fetchone()[0]
    # Validator-only selection writes and composite foreign keys protect this identity join.
    return db.execute('''SELECT COUNT(*) FROM gazette_page_validation_refs ref
        JOIN gazette_index_pages page ON page.index_id=ref.index_id AND page.page=ref.page AND page.accepted=1
        JOIN page_validation_selections current ON current.document_sha256=ref.document_sha256
          AND current.page=ref.page AND current.policy_id=ref.policy_id
          AND current.candidate_id=ref.candidate_id AND current.decision_id=ref.decision_id
        JOIN page_validation_decisions decision ON decision.id=current.decision_id AND decision.outcome='accepted'
        WHERE ref.index_id=? AND ref.generation=? AND ref.document_sha256=? AND ref.policy_id=?''',
        (index['id'],edition['generation'],edition['document']['sha256'],policy)).fetchone()[0]


def refresh_index_completeness(db, index, edition):
    """Retract a saved complete state when its indexed decision references no longer match."""
    if index['state']=='complete' and indexed_valid_pages(db,index,edition)!=edition['total_pages']:
        pending={**edition,'waiting_reason':'page_validation_changed'}
        db.execute("UPDATE gazette_indexing SET state='partial',payload=? WHERE id=?",(encode(pending),index['id']))
        return 'partial'
    return index['state']
