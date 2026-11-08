"""Link separately identified authorizations to editions through explicit official references."""
import hashlib
import json
import re

from collectors.banks import normalized, public_url
from .ingestion_storage import encode, identity, lock_admission_pool, lock_workspace_plan, workspace_plan
from .ingestion_authorization_reference import authorization_order_reference
from .notice_details import canonical_notice_id, notice_identifier


def retain_authorization_links(db, workspace, document, claims=()):
    """Retain links after the caller has fenced the owned document and every supplied claim."""
    if (not isinstance(workspace, dict) or not isinstance(document, dict) or workspace.get('kind') != 'edition'
            or not public_url(document.get('url')) or not isinstance(document.get('pages'), list)
            or not 1 <= len(document['pages']) <= 8 or not isinstance(claims, (list, tuple)) or len(claims) > 8):
        raise ValueError('Invalid bounded authorization allocation evidence')
    if any(not isinstance(claim, dict) or not isinstance(claim.get('quantity'), dict)
           or not isinstance(claim['quantity'].get('reference'), str) or not isinstance(claim.get('organization_id'), str)
           for claim in claims):
        raise ValueError('Invalid institution authorization claims')
    if workspace.get('identity_state') != 'confirmed' or workspace.get('institution_id') is None:
        return []
    if _document_notice(workspace, document) != canonical_notice_id(workspace['notice_id']):
        return []
    tables = document.get('allocation_tables', [])
    if (not isinstance(tables, list) or len(tables) > 8 or any(not isinstance(table, dict)
            or table.get('source_url') != document['url'] or table.get('document_sha256') != document.get('sha256')
            for table in tables)):
        raise ValueError('Invalid owned allocation table citations')
    references = _allocation_passages(document)
    rows = db.execute('SELECT * FROM workspace_authorizations WHERE institution_id=? ORDER BY id',
                      (workspace['institution_id'],)).fetchall()
    rows = [row for row in rows if any(passage['reference'] == json.loads(row['payload']).get('reference') for passage in references)]
    if not rows:
        return []
    if len(rows) > 32:
        raise ValueError('Authorization allocation exceeds its bounded identity batch')
    lock_admission_pool(db)
    lock_workspace_plan(db, workspace_plan(db, [workspace['id'], *{row['workspace_id'] for row in rows}]))
    links = []
    for row in rows:
        authorization = json.loads(row['payload'])
        reference = authorization.get('reference')
        matches = [passage for passage in references if passage['reference'] == reference]
        if not matches:
            continue
        scope = 'official-reference:' + identity({'authorization': row['id'], 'edition': workspace['id'],
            'document': document['sha256'] if 'sha256' in document else document['url']})
        proof = {'method': 'explicit_official_authorization_reference', 'citations': matches,
                 'allocation_complete': any(passage['allocation_complete'] for passage in matches),
                 **({'opening_vacancy_tables': tables} if tables else {})}
        matched_claims = [claim for claim in claims if claim['quantity']['reference'] == reference
                          and claim['organization_id'] == workspace['institution_id']]
        quantities = [claim['quantity'] for claim in matched_claims]
        if isinstance(authorization.get('quantity'), dict):
            quantities.append(authorization['quantity'])
        if matched_claims:
            proof['institution_claims'] = matched_claims
        if quantities and tables:
            from .ingestion_allocation_comparison import compare_vacancy_quantities
            # The caller fences currentness; comparison also requires identical role scope.
            valid = all(isinstance(value.get('role'), str) and type(value.get('total')) is int for value in quantities)
            scopes = {(value['role'], value['total']) for value in quantities} if valid else set()
            proof['quantity_comparison'] = (compare_vacancy_quantities(quantities[0], tables) if len(scopes) == 1 else
                                             {'state': 'unresolved', 'reason': 'conflicting_authorization_claims'})
        proof['numeric_allocation_complete'] = (bool(matched_claims)
            and proof.get('quantity_comparison', {}).get('state') == 'equal')
        db.execute('''INSERT INTO authorization_editions VALUES (?,?,?,?) ON CONFLICT(authorization_id,workspace_id,scope_key)
            DO UPDATE SET payload=excluded.payload''', (row['id'], workspace['id'], scope, encode(proof)))
        _refresh_allocation(db, row['id'], row['workspace_id'])
        db.execute('INSERT INTO authorization_allocation_watches VALUES (?,0) ON CONFLICT DO NOTHING', (workspace['id'],))
        links.append({'authorization_id': row['id'], 'workspace_id': workspace['id'], **proof})
    return links


def _document_notice(workspace, document):
    notice = canonical_notice_id(notice_identifier(document))
    if notice is not None:
        return notice
    # Dashed agency-specific headers require the existing operative-issuer proof.
    issuer = workspace.get('institution')
    if not isinstance(issuer, str) or not issuer.strip():
        return None
    from .ingestion_opening_header import opening_preview_identity
    first = document['pages'][:1]
    if not first or first[0].get('page') != 1:
        return None
    parsed = opening_preview_identity(first, issuer)
    return canonical_notice_id(parsed['notice_id']) if parsed['state'] == 'verified' else None


def _allocation_passages(document):
    passages = []
    for page in document['pages']:
        if (not isinstance(page, dict) or not isinstance(page.get('text'), str) or type(page.get('page')) is not int
                or page['page'] < 1 or page.get('validation', {}).get('accepted') is not True):
            raise ValueError('Authorization references require accepted page evidence')
        for paragraph in re.split(r'\n\s*\n', page['text']):
            text = ' '.join(normalized(paragraph).split())
            for match in re.finditer(r'\b(?:autorizad[oa]|autorizacao)\b.{0,100}?\bportaria(?:\s+|/\s*(?=[a-z]))', text):
                reference = authorization_order_reference(text[match.start():])
                if reference is None:
                    continue
                # A bare mention or statutory citation cannot allocate the authorization.
                passages.append({'reference': reference, 'source_url': document['url'],
                    'page': page['page'], 'passage': paragraph, 'text_sha256': hashlib.sha256(page['text'].encode()).hexdigest(),
                    'allocation_complete': _complete_reference(text)})
    return passages


def _complete_reference(text):
    if len(re.findall(r'\bportaria\b', text)) != 1 or re.search(r'\b(?:nao|podera|caso|parcialmente)\b', text):
        return False
    return re.search(r'\beste edital (?:esgota a autorizacao|utiliza integralmente a autorizacao)\b', text) is not None


def _refresh_allocation(db, authorization_id, workspace_id):
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    row = db.execute('SELECT payload FROM contest_workspaces WHERE id=?' + suffix, (workspace_id,)).fetchone()
    if row is None:
        raise ValueError('Authorization workspace is missing')
    payload = json.loads(row['payload'])
    proofs = [json.loads(item['payload']) for item in db.execute(
        'SELECT payload FROM authorization_editions WHERE authorization_id=? ORDER BY workspace_id,scope_key',
        (authorization_id,)).fetchall()]
    complete = [proof for proof in proofs if proof.get('allocation_complete') is True]
    # Numeric allocations cannot be summed or combined across documents/editions
    # until their non-overlapping scopes are independently established.
    if not complete and len(proofs) == 1 and proofs[0].get('numeric_allocation_complete') is True:
        complete = proofs
    if not complete and 'allocation_complete' not in payload:
        return
    evidence = complete[0] if complete else None
    if payload.get('allocation_complete') == bool(complete) and payload.get('allocation_evidence') == evidence:
        return
    payload.update(allocation_complete=bool(complete), allocation_evidence=evidence)
    db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (encode(payload), workspace_id))
    db.execute('''INSERT INTO authorization_allocation_watches VALUES (?,0)
        ON CONFLICT(workspace_id) DO UPDATE SET next_check_at=0''', (workspace_id,))
    db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
        ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1''', (workspace_id,))
