"""Persist and recheck one reviewed employer/organizer vacancy replacement."""

import argparse
from datetime import date, datetime
import json
from pathlib import Path
import re
from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.core.text import normalized
from rebuild.extraction.queue import StaleWork, _identity
from rebuild.institutions.source import decode
from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import connect
from rebuild.institutions.sync import boundary
from rebuild.catalog.act_evidence import _native_window_locked
from rebuild.catalog.act_scope import _reviewer
from rebuild.catalog.handoff_amendment_source import OBSERVATION_WINDOW, employer_annex, paired_sources
from rebuild.catalog.identity import MONTHS
from rebuild.catalog.opening_act_store import _observation, _read
from rebuild.catalog.organizer_referral import with_organizer_referral
from rebuild.catalog.replacement_row_policy import SECTIONS, native_row, prove
from rebuild.catalog.replacement_row_review import document, validate_part
from rebuild.catalog.replacement_successor_source import latest_successor, stable_review, successor_opening, successor_windows


def _validate(nomination):
    proofs = {'opening_proof_id','issuer_binding_id','referral_proof_id'}
    if type(nomination) is not dict or set(nomination)!={*proofs,'employer','organizer','original','annex'}:
        raise ValueError('One opening, referral, original annex and paired replacement nomination required')
    for name in proofs:
        _identity(nomination[name])
    for side in ('employer','organizer','original','annex'):
        selection = nomination[side]
        keys = {'parts'} if side=='original' else {'run_id','origin_id','parts'}
        if type(selection) is not dict or set(selection)!=keys or type(selection['parts']) is not dict:
            raise ValueError('Bounded replacement document selectors required')
        for key in keys-{'parts'}:
            _identity(selection[key])
        expected = {'header','row'} if side=='original' else {'heading','row'} if side=='annex' else set(SECTIONS)
        if set(selection['parts'])!=expected:
            raise ValueError('Complete named source regions are required')
        for part in selection['parts'].values():
            validate_part(part,scanned=side=='employer')
    if len(canonical(nomination))>12288:
        raise ValueError('The full replacement review exceeds its byte budget')


def _citation(window, parts):
    source = window.provenance['current_receipt']
    return {'source_url':source['source_url'],'document_digest':source['document_digest'],
            'origin_id':window.source.origin_id,'receipt_binding':window.source.receipt_binding,
            'pages':{name:part['page'] for name,part in parts.items()}}


def _code(parts, opening, previous):
    heading,row = parts['heading'],parts['row']
    expected = re.escape(opening['number'])
    signed = date.fromisoformat(opening['act_date'])
    printed_date = f'0?{signed.day} DE {MONTHS[signed.month-1]} DE {signed.year}'
    if (heading['page']!=row['page'] or heading['box'][3]>=row['box'][1] or len(row['lines'])!=1
            or not re.fullmatch(rf'EDITAL D[OE] CONCURSO PÚBLICO N[°º.O] {expected}, {printed_date} '
                                r'ANEXO II [–—-] Empregos Públicos e Locais das Vagas',heading['text'],re.I)):
        raise ValueError('Role code requires the original exact opening annex and one printed row')
    text = normalized(row['text'])
    suffix = normalized(f"{previous['title']} {previous['workplace']}")
    code = re.fullmatch(r'([1-9][0-9]{0,4}) '+re.escape(suffix),text)
    if code is None:
        raise ValueError('The exact original role and workplace do not resolve one matching role code')
    return int(code[1])


def _regions(connection, nomination, opening_scope, opening, referral, selection):
    opening_part, = opening_scope['fragments']
    run,origin = (opening_scope['source'][key] for key in ('run_id','origin_id'))
    checked_at, = connection.execute('SELECT clock_timestamp()').fetchone()
    original = _native_window_locked(connection,run,origin,opening_part['page'],1)
    active,employer = document(connection,nomination['employer'],scanned=True)
    copy,organizer = document(connection,nomination['organizer'])
    annex,annex_parts = document(connection,nomination['annex'])
    renewal = None
    if selection is not None:
        (active,copy,annex),config,policy,recorded_at = successor_windows(connection,selection,active,copy,annex)
    sources = paired_sources(connection,active,copy,original,opening,referral['assertions'],checked_at,
                             successor=selection is not None)
    annex_source = employer_annex(connection,active,annex,sources['institution'],opening)
    if selection is not None:
        renewal = successor_opening(connection,original,annex,opening,sources,selection,config,policy,recorded_at)
    original_row,original_parts = document(connection,{'run_id':run,'origin_id':origin,**nomination['original']})
    if original_row.source!=original.source or original_parts['row']['page']<=opening_part['page']:
        raise ValueError('Original role row must follow the verified original edital declaration')
    for window,parts in ((active,employer),(copy,organizer)):
        if parts['seal']['page']!=window.context['page_count']:
            raise ValueError('The paired act seal must appear on its final physical page')
    return (original,active,copy,annex), (original_parts,employer,organizer,annex_parts), sources,annex_source,renewal


def _derived(connection, nomination, referral, opening_scope, opening, selection):
    contest = referral['contest_id']
    opening_proof = nomination['opening_proof_id']
    act = _read(connection,opening_proof,_observation(opening_proof,opening_scope,opening,contest))
    if act['status']!='assigned':
        raise ValueError('Replacement requires a distinct assigned original opening act')
    documents,parts,sources,annex_source,renewal = _regions(connection,nomination,opening_scope,opening,referral,selection)
    original,employer,organizer,annex = parts
    published = sources['institution']['publication_date']
    number = opening['opening']
    issuer_id = opening['issuer']['institution_id']
    acronym = _issuer_acronym(connection,nomination['issuer_binding_id'])
    values = prove(employer,organizer,number,acronym,published)
    previous = native_row(original['header'],original['row'])
    if previous!=values['previous']:
        raise ValueError('The amendment before-table differs from the reviewed original role row')
    title,workplace = previous['title'],previous['workplace']
    code = _code(annex,number,previous)
    result = {'contest_id':contest,'opening_act_id':act['act_id'],'issuer_name':opening['issuer']['name'],
              'opening_number':number['number'],'opening_signed_on':number['act_date'],
              'source_checked_at':max(item['event_checked_at'] for item in sources.values()),
              'amendment':{**values['identity'],'published_on':published},
              'offering':{'code':code,'regime':opening['subject']['regime_as_printed'],
                           'previous':previous,'replacement':values['replacement']},
              'lifecycle':'verification_pending','selection_eligible':False}
    names = ('opening','employer','organizer','annex')
    result['citations'] = {name:_citation(window,regions)
                          for name,window,regions in zip(names,documents,parts,strict=True)}
    result['citations']['opening']['pages']['declaration'] = opening_scope['fragments'][0]['page']
    details = [{key:{field:value for field,value in part.items() if field!='lines'}
                for key,part in regions.items()} for regions in parts]
    evidence = {'version':1,'result':result,'sources':{**sources,'annex':annex_source},
                'regions':dict(zip(names,details,strict=True)),
                'native_policy_revision':documents[0].context['policy_revision'],
                'route':{key:documents[1].context[key] for key in ('source_key','listing_key','route_generation','scan_id')},
                'opening_scope':opening_scope,'publication':opening['publication']}
    if renewal is not None:
        evidence['renewal'] = renewal
    return evidence,issuer_id,{'title':title,'original_workplace':workplace}


def _issuer_acronym(connection, binding):
    value, = connection.execute('''SELECT policy->>'notice_acronym'
        FROM public.dentro_iaia_handoff_canonical_issuer WHERE binding_id=%s''',(binding,)).fetchone()
    return value


def _identity_rows(connection, evidence, issuer, label, *, create):
    result = evidence['result']
    contest,amendment,code = result['contest_id'],result['amendment'],result['offering']['code']
    key = amendment['sei_document']
    if create:
        connection.execute('''INSERT INTO public.dentro_iaia_handoff_amendment_act
            (institution_id,sei_document,act_id,contest_id,identity) VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (institution_id,sei_document) DO NOTHING''',(issuer,key,uuid4(),contest,Jsonb(amendment)))
        connection.execute('''INSERT INTO public.dentro_iaia_handoff_offering
            (contest_id,role_code,offering_id,designation) VALUES (%s,%s,%s,%s)
            ON CONFLICT (contest_id,role_code) DO NOTHING''',(contest,code,uuid4(),Jsonb(label)))
    act = connection.execute('''SELECT act_id,contest_id,identity FROM public.dentro_iaia_handoff_amendment_act
        WHERE (institution_id,sei_document)=(%s,%s)''',(issuer,key)).fetchone()
    offering = connection.execute('''SELECT offering_id,designation FROM public.dentro_iaia_handoff_offering
        WHERE (contest_id,role_code)=(%s,%s)''',(contest,code)).fetchone()
    if act is None or offering is None or (str(act[1]),act[2],offering[1])!=(contest,amendment,label):
        raise ValueError('The individual amendment or stable offering conflicts with its earlier identity')
    return str(act[0]),str(offering[0])


def _run(connection, nomination, apply, *, selection=None):
    _validate(nomination)

    def locked(connection,referral,scope,opening):
        try:
            evidence,issuer,label = _derived(connection,nomination,referral,scope,opening,selection)
        except StaleWork:
            raise
        except ValueError as error:
            if selection is None:
                raise
            raise StaleWork('The exact successor no longer verifies the reviewed source paths') from error
        identity = digest(canonical([nomination,evidence]))
        return apply(connection,identity,evidence,issuer,label)

    result = with_organizer_referral(connection,nomination['opening_proof_id'],nomination['issuer_binding_id'],
                                     nomination['referral_proof_id'],locked)
    if isinstance(result,dict) and result.get('status')=='pending' and result.get('review_proof_id')==nomination['opening_proof_id']:
        raise StaleWork('Opening or organizer authority is pending: '+result['reason'])
    return result


def _stored(connection, identity):
    return connection.execute('''SELECT nomination,evidence,amendment_act_id,offering_id,reviewer,reason,reviewed_anchor_id,successor_scan_id
        FROM public.dentro_iaia_handoff_replacement_row WHERE proof_id=%s''',(identity,)).fetchone()


def _result(identity, evidence, act, offering):
    sources = evidence['sources']
    earliest = min(datetime.fromisoformat(sources[key]['event_checked_at']) for key in ('institution','organizer'))
    return {'proof_id':identity,'amendment_act_id':str(act),'offering_id':str(offering),**evidence['result'],
            'authority_expires_at':(earliest+OBSERVATION_WINDOW).isoformat()}


def _save(connection, ident, nomination, evidence, act, offering, reviewer, reason, *, anchor=None, scan=None):
    connection.execute('''INSERT INTO public.dentro_iaia_handoff_replacement_row
        (proof_id,opening_proof_id,referral_proof_id,issuer_binding_id,amendment_act_id,offering_id,
         nomination,evidence,reviewer,reason,reviewed_anchor_id,successor_scan_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (proof_id) DO NOTHING''',
        (ident,nomination['opening_proof_id'],nomination['referral_proof_id'],nomination['issuer_binding_id'],
         act,offering,Jsonb(nomination),Jsonb(evidence),reviewer,reason,anchor,scan))
    saved = _stored(connection,ident)
    if saved[:2]!=(nomination,evidence) or tuple(map(str,saved[2:4]))!=(act,offering) or saved[6:]!=(anchor,scan):
        raise ValueError('Immutable reviewed replacement differs')


def record_replacement_row(connection, nomination, reviewer, reason):
    """Record an operator reviewed replacement under the exact currently locked source authorities."""
    _reviewer(reviewer,reason)

    def store(connection,ident,evidence,issuer,label):
        act,offering = _identity_rows(connection,evidence,issuer,label,create=True)
        _save(connection,ident,nomination,evidence,act,offering,reviewer,reason)
        return _result(ident,evidence,act,offering)

    return _run(connection,nomination,store)


def _lineage(connection, proof_id, prior):
    anchor_id,scan = prior[6:]
    if anchor_id is None:
        return proof_id,prior,None
    anchor = _stored(connection,anchor_id)
    renewal = prior[1]['renewal']
    if (anchor is None or anchor[6] is not None or anchor[0]!=prior[0] or anchor[2:6]!=prior[2:6]
            or anchor_id!=digest(canonical(list(anchor[:2])))
            or (renewal['reviewed_proof_id'],renewal['observation']['scan_id'])!=(anchor_id,scan)):
        raise ValueError('The successor must retain its exact human-reviewed nomination')
    return anchor_id,anchor,{key:renewal[key] for key in ('reviewed_proof_id','observation')}


def renew_replacement_row(connection, proof_id, operation):
    """Use a fresh paired successor only when it replays the original human review unchanged."""
    boundary(connection)
    _identity(proof_id)
    with connection.transaction():
        prior = _stored(connection,proof_id)
        if prior is None or proof_id!=digest(canonical(list(prior[:2]))):
            raise ValueError('Unknown or altered replacement proof')
        anchor_id,anchor,_ = _lineage(connection,proof_id,prior)
        observation = latest_successor(connection,prior[1]['route'])
    selection = {'reviewed_proof_id':anchor_id,'observation':observation}

    def renew(connection,ident,evidence,issuer,label):
        act,offering = _identity_rows(connection,evidence,issuer,label,create=False)
        prior_checked = datetime.fromisoformat(prior[1]['result']['source_checked_at'])
        checked = (datetime.fromisoformat(evidence['sources'][kind]['event_checked_at'])
                   for kind in ('institution','organizer'))
        if (any(item<=prior_checked for item in checked) or stable_review(evidence)!=stable_review(anchor[1])
                or (act,offering)!=tuple(map(str,anchor[2:4])) or _stored(connection,proof_id)!=prior
                or _stored(connection,anchor_id)!=anchor):
            raise StaleWork('The successor must reverify the unchanged reviewed row with two later official receipts')
        reviewer,reason = anchor[4:6]
        _save(connection,ident,anchor[0],evidence,act,offering,reviewer,reason,
              anchor=anchor_id,scan=observation['scan_id'])
        return operation(connection,_result(ident,evidence,act,offering))

    return _run(connection,anchor[0],renew,selection=selection)


def with_replacement_row(connection, proof_id, operation):
    """Call operation(connection, result) only while the reviewed current replacement authority is locked."""
    boundary(connection)
    _identity(proof_id)
    if not callable(operation):
        raise ValueError('A transactional replacement operation is required')
    with connection.transaction():
        prior = _stored(connection,proof_id)
        if prior is None:
            raise ValueError('Unknown replacement review')
        anchor_id,anchor,selection = _lineage(connection,proof_id,prior)

    def read(connection,ident,evidence,issuer,label):
        act,offering = _identity_rows(connection,evidence,issuer,label,create=False)
        if ((ident,evidence,act,offering)!=(proof_id,prior[1],str(prior[2]),str(prior[3]))
                or _stored(connection,proof_id)!=prior
                or selection is not None and (stable_review(evidence)!=stable_review(anchor[1])
                                              or _stored(connection,anchor_id)!=anchor)):
            raise StaleWork('The saved review differs from current replacement evidence')
        return operation(connection,_result(ident,evidence,act,offering))

    return _run(connection,prior[0],read,selection=selection)


def main():
    """Register or read one exact operator-reviewed handoff vacancy replacement."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('record','read'))
    parser.add_argument('--review',type=Path)
    parser.add_argument('--proof')
    parser.add_argument('--reviewer')
    parser.add_argument('--reason')
    args = parser.parse_args()
    if args.action=='record' and (args.review is None or not 1<=args.review.stat().st_size<=12288):
        parser.error('A bounded local review file is required')
    if args.action=='read' and args.proof is None:
        parser.error('Select an existing exact --proof')
    with connect() as connection:
        if args.action=='record':
            result = record_replacement_row(connection,decode(args.review.read_bytes()),args.reviewer,args.reason)
        else:
            result = with_replacement_row(connection,args.proof,lambda _connection,answer:answer)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False,sort_keys=True))


if __name__=='__main__':
    main()
