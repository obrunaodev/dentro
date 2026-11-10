"""Bind owned act ranges to exact selected page-validation decisions."""
import hashlib

from .page_validation_readers import resolved_page


def unit_validation_rows(association, generation, digest, rows, decisions):
    """Resolve only current decision-bound owned ranges from one bounded reference batch."""
    if (not isinstance(association,str) or type(generation) is not int or generation < 1
            or not isinstance(rows,list) or not isinstance(decisions,dict)):
        raise ValueError('Invalid owned validation rows')
    result=[]
    for row in rows:
        if row['association_id'] != association or row['generation'] != generation:
            raise ValueError('Act reference belongs to another association')
        decision=decisions.get(row['page'])
        if (decision is None or decision['state'] != 'accepted'
                or row['candidate_id'] != decision['candidate_id'] or row['decision_id'] != decision['decision_id']
                or row['policy_id'] != decision['policy_id'] or row['document_sha256'] != digest):
            raise ValueError('Stored act validation requires requalification')
        page=resolved_page(decision)
        text=page['text']
        if hashlib.sha256(text.encode()).hexdigest() != row['text_sha256']:
            raise ValueError('Stored act locator requires requalification against changed page text')
        lines=text.splitlines()
        if not 1 <= row['first_line'] <= row['last_line'] <= len(lines):
            raise ValueError('Stored act line range requires requalification')
        # Full-page layout may contain neighbouring acts; expose only the owned text range.
        result.append({'page':page['page'],'text':'\n'.join(lines[row['first_line']-1:row['last_line']]),
            'text_sha256':row['text_sha256'],'first_line':row['first_line'],'last_line':row['last_line'],
            'validation':{**page['validation'],'scope':'isolated_act'}})
    return result


def validation_refs(db, association_id, generation, pages):
    """Load owned range and decision references together, without loading neighbouring acts."""
    if (not isinstance(association_id,str) or type(generation) is not int or generation < 1
            or not isinstance(pages,(tuple,list)) or not 1 <= len(pages) <= 16
            or any(type(page) is not int or not 1 <= page <= 10000 for page in pages)):
        raise ValueError('Invalid owned page reference batch')
    return db.execute('''SELECT r.*,v.document_sha256,v.policy_id,v.candidate_id,v.decision_id
        FROM ingestion_unit_page_refs r LEFT JOIN ingestion_unit_validation_refs v
        ON v.association_id=r.association_id AND v.generation=r.generation AND v.page=r.page
        WHERE r.association_id=? AND r.generation=? AND r.page IN ('''+','.join('?' for _ in pages)+') ORDER BY r.page',
        (association_id,generation,*pages)).fetchall()
