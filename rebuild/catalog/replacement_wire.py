"""Validate the transport of a reviewed public replacement row."""

from datetime import date, datetime, timedelta
from urllib.parse import urlsplit

if __package__:
    from .official_wire import _DATE, _ENVELOPE, _OFFERING_SCOPE
    from rebuild.delivery.contract import ContractError, DIGEST, MAX_WIRE_BYTES, REV, UUID, canonical, check, digest
else:
    from official_wire import _DATE, _ENVELOPE, _OFFERING_SCOPE
    from rebuild.delivery.contract import ContractError, DIGEST, MAX_WIRE_BYTES, REV, UUID, canonical, check, digest


VERSION = '2.2.0'
_HEADER = {**_ENVELOPE,'schema_version':('enum',VERSION)}
_LABEL = ('str',1,200,r'[^\x00-\x1f\x7f]+')
_PAGE = ('int',1,2000)
_CLOCK = ('str',20,40,r'[0-9T:Z+.-]+')
_CITATIONS = {'opening','annex','employer','organizer'}
AMENDMENT_PAGES = frozenset({'previous_row','replacement_marker','replacement_row','seal'})
_CITATION = {'source_url':('str',1,512,r'[!-~]+'),'document_digest':DIGEST,
             'origin_id':DIGEST,'receipt_binding':DIGEST}
_VACANCIES = {key:('int',0,99999) for key in ('total','open','pcd','ppp')}
_ROW = {'title':_LABEL,'workplace':_LABEL,'weekly_hours':('int',1,168),
        'salary_brl_cents':('int',1,100_000_000),'vacancies':_VACANCIES}
_AMENDMENT = {'ordinal':('str',1,32,r'[a-záéíóúâêôçãõ]+'),'signed_on':_DATE,'published_on':_DATE,
              'sei_document':('str',1,20,r'[0-9]+'),'process':('str',1,60,r'[0-9./-]+')}
_PROOF = {'proof_id':DIGEST,'contest_id':UUID,'opening_act_id':UUID,'amendment_act_id':UUID,'offering_id':UUID,
          'issuer_name':_LABEL,'opening_number':('str',3,24,r'[0-9]{1,8}/[0-9]{4}'),'opening_signed_on':_DATE,
          'amendment':_AMENDMENT,'source_checked_at':_CLOCK,'authority_expires_at':_CLOCK,
          'offering':{'code':('int',1,99999999),'regime':_LABEL,'previous':_ROW,'replacement':_ROW},
          'lifecycle':('enum','verification_pending')}
_BASE = {'contest_id':UUID,'revision':REV,'effective_scope':_OFFERING_SCOPE}
_HOLD = {**_BASE,'variant':('enum','replacement_hold'),'proof_id':DIGEST,
         'reference_revision':REV,'reference_payload_digest':DIGEST}


def validate_restoration(payload, hold, reference):
    """Require a new paired observation after the exact held replacement revision."""
    if (payload['variant'], hold['variant'], reference['variant']) != (
            'reviewed_replacement', 'replacement_hold', 'reviewed_replacement'):
        raise ContractError('Replacement restoration requires a reviewed replacement hold and reference')
    proof, previous = payload['replacement'], reference['replacement']
    if (hold['reference_revision'] != reference['revision']
            or hold['proof_id'] != previous['proof_id'] or hold['reference_payload_digest'] != digest(reference)
            or payload['revision'] != hold['revision'] + 1
            or len({item['contest_id'] for item in (payload, hold, reference)}) != 1
            or any(item['effective_scope'] != hold['effective_scope'] for item in (payload, reference))
            or proof['proof_id'] == previous['proof_id']
            or proof['amendment']['published_on'] < previous['amendment']['published_on']
            or datetime.fromisoformat(proof['authority_expires_at']) - timedelta(days=1)
                <= datetime.fromisoformat(previous['source_checked_at'])):
        raise ContractError('Replacement restoration requires a newer paired review of the exact held scope')


def _citation(value, name):
    if type(value) is not dict:
        raise ContractError('replacement: citation object required')
    check({key:item for key,item in value.items() if key!='pages'},_CITATION)
    pages = value.get('pages')
    if type(pages) is not dict or not 1<=len(pages)<=4:
        raise ContractError('replacement: exact bounded citation pages required')
    for key, page in pages.items():
        check(key,('str',1,32,r'[a-z][a-z0-9_]*'))
        check(page,_PAGE)
    try:
        url = urlsplit(value['source_url'])
    except ValueError as error:
        raise ContractError('replacement: invalid citation URL') from error
    if (url.scheme!='https' or not url.hostname or '.' not in url.hostname or url.username is not None
            or url.password is not None or url.netloc!=url.hostname or url.fragment):
        raise ContractError('replacement: absolute public citation URL required')
    if name in ('employer','organizer') and (set(pages)!=AMENDMENT_PAGES
            or not pages['previous_row']<=pages['replacement_marker']<=pages['replacement_row']<=pages['seal']):
        raise ContractError('replacement: chronological amendment locations required')


def _review(proof):
    if type(proof) is not dict or proof.get('selection_eligible') is not False:
        raise ContractError('replacement: verified row must keep selection pending')
    check({key:item for key,item in proof.items() if key not in ('selection_eligible','citations')},_PROOF)
    try:
        checked = datetime.fromisoformat(proof['source_checked_at'])
        expires = datetime.fromisoformat(proof['authority_expires_at'])
        signed = date.fromisoformat(proof['opening_signed_on'])
        revised = tuple(date.fromisoformat(proof['amendment'][key]) for key in ('signed_on','published_on'))
    except ValueError as error:
        raise ContractError('replacement: invalid evidence dates') from error
    if (checked.utcoffset()!=timedelta(0) or expires.utcoffset()!=timedelta(0)
            or not checked<expires<=checked+timedelta(days=1)
            or not signed<=revised[0]<=revised[1]<=checked.date()):
        raise ContractError('replacement: evidence dates out of order')
    for row in (proof['offering']['previous'],proof['offering']['replacement']):
        vacancies = row['vacancies']
        if vacancies['total'] != sum(vacancies[key] for key in ('open','pcd','ppp')):
            raise ContractError('replacement: vacancy count does not reconcile')
    citations = proof.get('citations')
    if type(citations) is not dict or set(citations)!=_CITATIONS:
        raise ContractError('replacement: all four citations are required')
    for name,value in citations.items():
        _citation(value,name)
    employers = (citations['employer'],citations['organizer'])
    if any(employers[0][key]==employers[1][key] for key in _CITATION):
        raise ContractError('replacement: independent amendment renditions are required')


def validate_payload(payload):
    """Validate one approved replacement review or its exact hold."""
    if type(payload) is not dict:
        raise ContractError('replacement: payload object required')
    if payload.get('variant')=='reviewed_replacement':
        check({key:item for key,item in payload.items() if key!='replacement'},
              {**_BASE,'variant':('enum','reviewed_replacement')})
        proof = payload.get('replacement')
        _review(proof)
        scope = payload['effective_scope']
        if (proof['contest_id'],proof['opening_act_id'],proof['offering_id']) != (
                payload['contest_id'],scope['act_id'],scope['offering_id']):
            raise ContractError('replacement: proof differs from effective offering scope')
        ids = (proof['contest_id'],proof['opening_act_id'],proof['amendment_act_id'],proof['offering_id'])
    else:
        check(payload,_HOLD)
        if payload['revision']!=payload['reference_revision']+1:
            raise ContractError('replacement: hold must immediately follow the referenced revision')
        scope = payload['effective_scope']
        ids = (payload['contest_id'],scope['act_id'],scope['offering_id'])
    if len(set(ids))!=len(ids):
        raise ContractError('replacement: distinct contest, act and offering identifiers required')
    return payload


def validate_envelope(message):
    """Bind one replacement packet to the existing signed ordered catalog lane."""
    if type(message) is not dict or set(message)!={*_HEADER,'payload'}:
        raise ContractError('replacement: exact envelope keys required')
    check({key:message[key] for key in _HEADER},_HEADER)
    payload = validate_payload(message['payload'])
    if digest(payload)!=message['payload_digest'] or len(canonical(message))>MAX_WIRE_BYTES:
        raise ContractError('replacement: invalid envelope digest or size')
    return message
