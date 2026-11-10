"""Store immutable page-validation records and verify exact selection identities."""
import hashlib
import json
import math
import re

from .ingestion_storage import encode, identity

_HASH = re.compile(r'^[0-9a-f]{64}$')
_STAGES = ('native', 'layout', 'ocr', 'vision')
_OUTCOMES = ('accepted', 'rejected', 'unresolved')


def _hash(value):
    if not isinstance(value, str) or not _HASH.fullmatch(value):
        raise ValueError('Expected lowercase SHA-256')
    return value


def _text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 240:
        raise ValueError('Expected bounded nonempty text')
    return value


def _encode_decimals(value):
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError('Non-finite decimal')
        return {'$dentro_float64': value.hex()}
    if value is None or type(value) in (bool, int, str):
        return value
    if isinstance(value, list):
        return [_encode_decimals(item) for item in value]
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        if '$dentro_float64' in value:
            raise ValueError('Reserved decimal marker')
        return {key: _encode_decimals(item) for key, item in value.items()}
    raise ValueError('Noncanonical JSON value')


def _decode_decimals(value):
    if isinstance(value, list):
        return [_decode_decimals(item) for item in value]
    if isinstance(value, dict):
        if set(value) == {'$dentro_float64'}:
            result = float.fromhex(value['$dentro_float64'])
            if not math.isfinite(result) or result.hex() != value['$dentro_float64']:
                raise ValueError('Invalid stored decimal')
            return result
        return {key: _decode_decimals(item) for key, item in value.items()}
    return value


def _canonical(value):
    encoded = _encode_decimals(value)
    if isinstance(encoded, dict):
        return encode(encoded)
    result = json.dumps(encoded, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    if len(result.encode('utf-8')) > 1048576:
        raise ValueError('Ingestion payload exceeds 1 MiB')
    return result


def _content_hash(value):
    return hashlib.sha256(_canonical(value).encode('utf-8')).hexdigest()


def retain_candidate(db, document_sha256, page, stage, payload, extractor_revision, extractor_config_sha256):
    """Append a content-addressed candidate without overwriting an earlier candidate."""
    _hash(document_sha256)
    _hash(extractor_config_sha256)
    _text(extractor_revision)
    if type(page) is not int or page < 1 or stage not in _STAGES or not isinstance(payload, dict):
        raise ValueError('Invalid page candidate')
    if type(payload.get('page')) is not int or payload['page'] != page or not isinstance(payload.get('text'), str):
        raise ValueError('Candidate content does not match page')
    if any(key in payload for key in ('validation', 'independent_verification')):
        raise ValueError('Candidate must not contain trust claims')
    body = _canonical(payload)
    fields = {'domain': 'dentro.page-candidate.v1', 'document_sha256': document_sha256, 'page': page,
              'stage': stage, 'content_sha256': _content_hash(payload), 'extractor_revision': extractor_revision,
              'extractor_config_sha256': extractor_config_sha256}
    candidate_id = identity(fields)
    db.execute('INSERT INTO page_validation_candidates VALUES (?,?,?,?,?,?,?) ON CONFLICT DO NOTHING',
               (candidate_id, document_sha256, page, stage, body, extractor_revision, extractor_config_sha256))
    return candidate_id


def retain_policy(db, validator_revision, options_sha256, dependency_contract_revision):
    """Append an immutable validator policy identity."""
    fields = {'domain': 'dentro.page-policy.v1', 'validator_revision': _text(validator_revision),
              'options_sha256': _hash(options_sha256), 'dependency_contract_revision': _text(dependency_contract_revision)}
    policy_id = identity(fields)
    db.execute('INSERT INTO page_validation_policies VALUES (?,?) ON CONFLICT DO NOTHING',
               (policy_id, _canonical(fields)))
    return policy_id


def retain_decision(db, candidate_id, policy_id, dependencies, outcome, reason, result):
    """Append one immutable result for an exact candidate, policy and dependency manifest."""
    _hash(candidate_id)
    _hash(policy_id)
    if outcome not in _OUTCOMES or not isinstance(dependencies, list) or not isinstance(result, dict):
        raise ValueError('Invalid page decision')
    _text(reason)
    for item in dependencies:
        if not isinstance(item, dict) or set(item) != {'role', 'ordinal', 'kind', 'id'}:
            raise ValueError('Invalid dependency')
        _text(item['role'])
        _hash(item['id'])
        if type(item['ordinal']) is not int or item['ordinal'] < 0 or item['kind'] not in ('candidate', 'evidence'):
            raise ValueError('Invalid dependency')
    if dependencies != sorted(dependencies, key=lambda item: (item['role'], item['ordinal'], item['kind'], item['id'])):
        raise ValueError('Dependencies must be sorted')
    if len({(item['role'], item['ordinal']) for item in dependencies}) != len(dependencies):
        raise ValueError('Duplicate dependency role and ordinal')
    candidate = db.execute('SELECT document_sha256,page FROM page_validation_candidates WHERE id=?', (candidate_id,)).fetchone()
    policy = db.execute('SELECT id FROM page_validation_policies WHERE id=?', (policy_id,)).fetchone()
    if candidate is None or policy is None:
        raise ValueError('Candidate or policy does not exist')
    evaluation = identity({'domain': 'dentro.page-evaluation.v1', 'candidate_id': candidate_id,
                           'policy_id': policy_id, 'dependency_manifest_sha256': _content_hash(dependencies)})
    decision_id = identity({'domain': 'dentro.page-decision.v1', 'evaluation_key': evaluation,
                            'outcome': outcome, 'reason': reason, 'result_sha256': _content_hash(result)})
    db.execute('''INSERT INTO page_validation_decisions VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING''',
               (decision_id, evaluation, candidate_id, candidate['document_sha256'], candidate['page'], policy_id,
                _canonical(dependencies), outcome, reason, _canonical(result)))
    stored = db.execute('SELECT id FROM page_validation_decisions WHERE evaluation_key=?', (evaluation,)).fetchone()
    if stored is None or stored['id'] != decision_id:
        raise ValueError('Conflicting immutable page decision')
    return decision_id


def _resolved_selection(row):
    row = dict(row)
    payload = _decode_decimals(json.loads(row['candidate_payload']))
    candidate_id = identity({'domain':'dentro.page-candidate.v1','document_sha256':row['document_sha256'],
        'page':row['page'],'stage':row['stage'],'content_sha256':_content_hash(payload),
        'extractor_revision':row['extractor_revision'],'extractor_config_sha256':row['extractor_config_sha256']})
    policy = json.loads(row['policy_payload'])
    dependencies = json.loads(row['dependencies'])
    result = _decode_decimals(json.loads(row['result']))
    evaluation = identity({'domain':'dentro.page-evaluation.v1','candidate_id':row['candidate_id'],
        'policy_id':row['policy_id'],'dependency_manifest_sha256':_content_hash(dependencies)})
    decision = identity({'domain':'dentro.page-decision.v1','evaluation_key':evaluation,
        'outcome':row['outcome'],'reason':row['reason'],'result_sha256':_content_hash(result)})
    if (candidate_id != row['candidate_id'] or identity(policy) != row['policy_id']
            or evaluation != row['evaluation_key'] or decision != row['decision_id']
            or type(payload.get('page')) is not int or payload['page'] != row['page'] or not isinstance(payload.get('text'),str)):
        raise ValueError('Stored validation identity mismatch')
    resolved = {'state':row['outcome'],'selection_generation':row['generation'],'stage':row['stage'],
        'candidate_id':row['candidate_id'],'decision_id':row['decision_id'],'policy_id':row['policy_id'],'reason':row['reason']}
    if row['outcome'] == 'accepted':
        resolved['candidate'] = payload
        if 'document_bounds' in result:
            bounds=result['document_bounds']
            if (not isinstance(bounds,dict) or bounds.get('sha256') != row['document_sha256']
                    or type(bounds.get('total_pages')) is not int or not row['page'] <= bounds['total_pages'] <= 10000
                    or type(bounds.get('bytes')) is not int or bounds['bytes'] < 1):
                raise ValueError('Invalid stored document bounds')
            resolved['document_bounds']=bounds
    return resolved


def _resolve_selected(db, document_sha256, policy_id, predicate, parameters):
    rows = db.execute('''SELECT s.*,d.outcome,d.reason,d.evaluation_key,d.dependencies,d.result,
        c.payload AS candidate_payload,c.stage,c.extractor_revision,c.extractor_config_sha256,
        p.payload AS policy_payload FROM page_validation_selections s
        JOIN page_validation_decisions d ON d.id=s.decision_id AND d.candidate_id=s.candidate_id
            AND d.document_sha256=s.document_sha256 AND d.page=s.page AND d.policy_id=s.policy_id
        JOIN page_validation_candidates c ON c.id=s.candidate_id AND c.document_sha256=s.document_sha256 AND c.page=s.page
        JOIN page_validation_policies p ON p.id=s.policy_id
        WHERE s.document_sha256=? AND s.policy_id=?''' + predicate + ' ORDER BY s.page',
        (document_sha256,policy_id,*parameters)).fetchall()
    return {row['page']:_resolved_selection(row) for row in rows}


def resolve_pages(db, document_sha256, policy_id, first=1, count=128):
    """Resolve one bounded page range under the exact requested policy, without extraction."""
    _hash(document_sha256)
    _hash(policy_id)
    if type(first) is not int or first < 1 or type(count) is not int or not 1 <= count <= 128:
        raise ValueError('Invalid validation page range')
    return _resolve_selected(db,document_sha256,policy_id,' AND s.page>=? AND s.page<?',(first,first+count))


def resolve_page(db, document_sha256, page, policy_id):
    """Resolve an exact current selection without recomputing extraction or validation."""
    return resolve_pages(db,document_sha256,policy_id,page,1).get(page,{'state':'missing'})


def resolve_page_set(db, document_sha256, policy_id, pages):
    """Resolve at most sixteen sparse pages in one identity-checked database query."""
    _hash(document_sha256)
    _hash(policy_id)
    if (not isinstance(pages,(list,tuple)) or not 1 <= len(pages) <= 16
            or any(type(page) is not int or not 1 <= page <= 10000 for page in pages)):
        raise ValueError('Invalid sparse page selection')
    return _resolve_selected(db,document_sha256,policy_id,' AND s.page IN ('+','.join('?' for _ in pages)+')',pages)
