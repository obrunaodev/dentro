"""Verify the original edital's exact organizer and publication referral clauses."""

import argparse
import json
import re

from rebuild.core.urls import canonical_url
from rebuild.extraction.queue import _identity
from rebuild.institutions.sync import connect
from rebuild.catalog.act_evidence import read_native_window
from rebuild.catalog.act_scope import _current_review_locked, read_scope
from rebuild.catalog.contest_identity_store import _existing, _pending, with_current_contest_opening
from rebuild.catalog.handoff_contest_policy import _lines


_NUMBER = r'[1-9][0-9]{0,2}\.(?:[0-9]{1,2}\.)?'
_NAME = r'[\wÀ-ÿ]+(?:[ -][\wÀ-ÿ]+){0,10}'
_WEBSITE = r'(?:https?://|www\.)[a-z0-9.-]+/?'
_RESPONSIBILITY = re.compile(
    rf'(?P<section>{_NUMBER}) O Concurso Público será regido por este edital, por seus anexos, avisos, '
    r'atos complementares e eventuais retificações, sendo sua execução de responsabilidade '
    rf'd[aoe] (?P<organizer>{_NAME}) até a homologação do resultado final\.',re.I,
)
_REFERRAL = re.compile(
    rf'(?P<section>{_NUMBER}) O edital completo deste Concurso Público estará disponível para consulta e download '
    rf'(?:nos endereços eletrônicos|no endereço eletrônico) (?P<urls>{_WEBSITE}(?:(?:, | e ){_WEBSITE}){{0,3}})\.',re.I,
)


def _clause(fragment, page, grammar):
    start,stop = fragment['start'],fragment['stop']
    if (fragment['part']!=0 or page['state']!='native_evidence'
            or not 0<start<stop<len(page['words']) or stop-start>150):
        return None
    before,words,after = page['words'][start-1],page['words'][start:stop],page['words'][stop]
    fields = ('page','candidate_id','decision_id','decision_digest')
    if (any(fragment[key]!=page[key] for key in fields) or fragment['words']!=words
            or before['bbox'][1]>=words[0]['bbox'][1] or words[-1]['bbox'][1]>=after['bbox'][1]
            or not re.fullmatch(_NUMBER,after['text']) or not (lines:=_lines(words))):
        return None
    result = grammar.fullmatch(' '.join(lines))
    if result is None:
        return None
    # Consecutive printed section numbers rule out a skipped clause or a table row.
    here = tuple(map(int,result['section'].rstrip('.').split('.')))
    following = tuple(map(int,after['text'].rstrip('.').split('.')))
    if following not in ((*here[:-1],here[-1]+1),(here[0]+1,)):
        return None
    return result


def _assertions(scope, window):
    fragments = scope['fragments']
    if (len(fragments)!=2 or scope['proof']['source']!=window['source']
            or scope['proof']['native_policy_revision']!=window['native_policy_revision']):
        return None
    pages = {page['page']:page for page in window['pages']}
    matches = [_clause(fragment,pages[fragment['page']],grammar)
               for fragment,grammar in zip(fragments,(_RESPONSIBILITY,_REFERRAL),strict=True)]
    if any(match is None for match in matches):
        return None
    responsibility,referral = matches
    urls = re.findall(_WEBSITE,referral['urls'],re.I)
    try:
        roots = [canonical_url(url if '://' in url else f'https://{url}') for url in urls]
    except ValueError:
        return None
    if (len(set(roots))!=len(roots) or any(not root.endswith('/') for root in roots)
            or responsibility['section']==referral['section']):
        return None
    return {'execution':{'banca_as_printed':responsibility['organizer'],
                         'mandate':'concurso_execution_through_final_homologation'},
            'original_edital_referral':{'urls_as_printed':urls,'discovery_roots':roots}}


def with_organizer_referral(connection, opening_proof, issuer_binding, clause_proof, operation):
    """Use the reviewed referral and original contest inside their shared authority transaction."""
    for identity in (opening_proof,issuer_binding,clause_proof):
        _identity(identity)
    scope = read_scope(connection,clause_proof)
    if scope['status']!='verified':
        return _pending(opening_proof,'organizer_scope_unavailable')
    proof = scope['proof']
    source = proof['source']
    pages = [fragment['page'] for fragment in scope['fragments']]
    if len(pages)!=2 or not 1<=pages[0]<=pages[1]<=3:
        return _pending(opening_proof,'organizer_scope_unsupported')
    window = read_native_window(connection,source['run_id'],source['origin_id'],
                                first_page=pages[0],limit=pages[-1]-pages[0]+1)
    assertions = _assertions(scope,window)
    if assertions is None:
        return _pending(opening_proof,'organizer_scope_unsupported')

    def read(connection, proof_id, opening, observation):
        contest = _existing(connection,proof_id,observation)
        if contest is None:
            return _pending(proof_id,'contest_identity_unassigned')
        if (opening['source']!=source or opening['native_policy_revision']!=proof['native_policy_revision']
                or _current_review_locked(connection,clause_proof,proof)['status']!='verified'):
            return _pending(proof_id,'organizer_scope_unavailable')
        referral = {'status':'reviewed_referral','contest_id':contest['contest_id'],'opening_proof_id':proof_id,
                    'clause_proof_id':clause_proof,'issuer_binding_id':issuer_binding,'source':source,
                    'fragments':proof['fragments'],'assertions':assertions,
                    'event_authority':False,'attachment_authority':False}
        return operation(connection,referral,opening,observation)

    return with_current_contest_opening(connection,opening_proof,read,pending=_pending,
                                        issuer_binding_id=issuer_binding)


def read_organizer_referral(connection, opening_proof, issuer_binding, clause_proof):
    """Read a reviewed opening's printed referrals while withholding downstream route authority."""
    return with_organizer_referral(connection,opening_proof,issuer_binding,clause_proof,
                                   lambda _connection,referral,_opening,_observation:referral)


def main():
    """Read the two reviewed native clauses for a current assigned contest opening."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--opening-proof',required=True)
    parser.add_argument('--issuer-binding',required=True)
    parser.add_argument('--clause-proof',required=True)
    args = parser.parse_args()
    with connect() as connection:
        result = read_organizer_referral(connection,args.opening_proof,args.issuer_binding,args.clause_proof)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))


if __name__=='__main__':
    main()
