"""Recognize narrowly proved full-authorization fulfilment in an original DOU edital."""

from datetime import date
import re

from psycopg.types.json import Jsonb

from rebuild.blind.handoff_html import dates, normalized
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.institutions.source import canonical, digest
from .act_delivery import publish_act
from .edition_full_allocation import career_label, derive_allocation
from .edition_opening_policy import _agency_key


# The DOU identifier is scoped to the authority in its exact publication hierarchy.
_MGI = 'Ministério da Gestão e da Inovação em Serviços Públicos/Gabinete da Ministra'
_MGI_ID = 'institution:' + digest(canonical(['dou-issuer-v1', normalized(_MGI)]))
_MGI_PORTARIA = r'portaria[ /](?:mgi|gm/mgi) n\s*[º°o.]{0,3}\s*'
_LINK = re.compile(r'\b(?:(?:em cumprimento|em atendimento) (?:a|da) (?:autorizacao concedida pela )?|'
                   r'tendo em vista a autorizacao por meio d[ae] )'
                   + _MGI_PORTARIA + r'(?P<number>[0-9.]{1,13}), de (?P<date>\d{1,2} de [a-z]+ de \d{4})')
_MGI_NUMBERED = re.compile(r'\b' + _MGI_PORTARIA + r'[0-9]')
_AUTHORIZATION_CONTEXT = re.compile(r'\b(?:autoriza\w+|em cumprimento|em atendimento)\b')
_ALL = re.compile(r'^,? para (?:a realizacao deste concurso publico e )?o provimento d[ae] '
                  r'totalidade d(?:os cargos|as vagas) autorizad(?:os|as)\b')
_AMBIGUOUS_ALLOCATION = re.compile(r'\b(?:parcial(?:mente)?|apenas|parte d[ao]s?|exclusivamente|etapa)\b')
_SCAN_LIMIT = 20000


def _identity(cite):
    number = cite['number']
    if not re.fullmatch(r'(?:[0-9]{1,8}|[0-9]{1,3}(?:\.[0-9]{3}){1,2})', number):
        raise ValueError('Authorization reference number is not printed unambiguously')
    signed_on, = dates(cite['date'])
    return {'issuer_id': _MGI_ID, 'kind': 'portaria', 'identifier': str(int(number.replace('.', ''))),
            'signed_on': signed_on}


def cited_authorization(article_text):
    """Find the one exact authorization named in an already reviewed opening declaration."""
    refs = list(_LINK.finditer(normalized(article_text[:_SCAN_LIMIT])))
    if len(refs) != 1:
        return None
    try:
        return _identity(refs[0])
    except ValueError:
        return None


def derive(article_text, prove, *, reviewed_role=None):
    """Find an explicit MGI authorization fulfillment with scope proved in owned printed words."""
    text = normalized(article_text[:_SCAN_LIMIT])
    indications = list(_LINK.finditer(text))
    contextual = [ref for ref in _MGI_NUMBERED.finditer(text)
                  if _AUTHORIZATION_CONTEXT.search(text[max(0, ref.start() - 90):ref.start()])]
    if not indications:
        return {'status': 'held', 'reason': 'authorization_reference_unverified'} if contextual else None
    if len(indications) != 1 or len(contextual) != 1:
        return {'status': 'held', 'reason': 'multiple_opening_authorizations'}
    cite = indications[0]
    all_scope = _ALL.match(text[cite.end():])
    allocation = derive_allocation(article_text, reviewed_role) if all_scope is None and reviewed_role is not None else None
    if all_scope is None and allocation is None:
        return {'status': 'held', 'reason': 'authorization_allocation_unresolved'}
    end = cite.end() + (all_scope.end() if all_scope else 0)
    if _AMBIGUOUS_ALLOCATION.search(text[max(0, cite.start() - 160):end + 160]):
        return {'status': 'held', 'reason': 'authorization_allocation_unresolved'}
    try:
        identity = _identity(cite)
        literal = text[cite.start():end]
        proof = prove(literal, 1, role=False)
    except ValueError:
        return {'status': 'held', 'reason': 'authorization_reference_unverified'}
    result = {'status': 'verified', 'identity': identity, 'proof': proof, 'literal': literal}
    if allocation is not None:
        result['allocation'] = allocation
    return result


def authorization_locked(connection, identity):
    """Return the exact referenced authorization as recorded in its latest snapshot."""
    row = connection.execute('''SELECT a.contest_id,current.snapshot,current.snapshot->>'lifecycle'
        FROM public.dentro_iaia_official_act_contest a
        JOIN LATERAL (SELECT snapshot FROM public.dentro_iaia_official_act_snapshot
            WHERE contest_id=a.contest_id ORDER BY revision DESC LIMIT 1) current ON true
        WHERE a.act_key=%s AND a.identity=%s FOR UPDATE OF a''',
        (act_key(identity), Jsonb(identity))).fetchone()
    if row is None:
        return None, None, None
    contest, snapshot, lifecycle = row
    original = next((act for act in snapshot['acts'] if act['identity'] == identity), None)
    return contest, original, lifecycle


def authorization_scope_digest(authorization):
    """Bind an opening's review to its exact effective authorization material."""
    return digest(canonical([authorization['identity'], authorization['published_on'],
                             authorization['source']['document_digest'], authorization['facts'].get('authorized_roles')]))


def opening_evidence(work, decision, authorization, *, institution_scope=None):
    """Construct the cited current act from one verified review and matched authorization."""
    review = work['approval']['review']
    candidate = work['candidate']
    link = decision['authorization_link']
    allocation = link.get('allocation', {})
    beneficiary = {**authorization['beneficiary']}
    if institution_scope is not None:
        beneficiary.update(level=institution_scope[0], power=institution_scope[1])
    return dict(identity=dict(issuer_id=review['issuer_id'], kind='edital', identifier=str(decision['number']),
                              signed_on=decision['signed_on']),
                references=[authorization['identity']], beneficiary=beneficiary,
                lifecycle='edital_published', published_on=candidate['date'],
                source=dict(url=candidate['gazette_url'], document_digest=work['manifest']['document_digest'],
                            proof_id=digest(canonical([decision['review_digest'], link]))),
                facts={'it_status': allocation.get('it_status', 'unresolved'),
                       'workplace_ufs': allocation.get('workplace_ufs'), 'authorization_locator': link,
                       'authorized_scope_digest': authorization_scope_digest(authorization)})


def authorization_issue(work, decision, issuer_name, authority):
    """Return the reason an exact authorization cannot support the reviewed opening."""
    link = decision['authorization_link']
    signed = decision['signed_on']
    if signed is None or date.fromisoformat(signed) < date.fromisoformat(link['identity']['signed_on']):
        return 'authorization_opening_signed_date_unresolved'
    if authority is None or authority['identity'] != link['identity'] or authority['lifecycle'] != 'authorized':
        return 'authorization_reference_unassigned'
    if work['candidate']['date'] < authority['published_on']:
        return 'authorization_opening_predates_publication'
    if _agency_key(authority['beneficiary']['name']) != _agency_key(issuer_name):
        return 'authorization_beneficiary_unverified'
    allocation = link.get('allocation')
    if allocation is not None:
        roles = authority['facts'].get('authorized_roles', [])
        if (type(roles) is not list or len(roles) != 1 or type(roles[0]) is not dict
                or not isinstance(roles[0].get('title'), str) or type(roles[0].get('vacancies')) is not int
                or career_label(roles[0]['title']) != allocation['title']
                or roles[0]['vacancies'] != allocation['vacancies']):
            return 'authorization_allocation_unresolved'
    return None


def link_opening(connection, work, decision, issuer_name, existing_contest):
    """Queue verified fulfillment only when scope and beneficiary match the exact authorization."""
    link = decision.get('authorization_link')
    if link is None:
        return None, existing_contest
    if link['status'] == 'held':
        return link['reason'], existing_contest
    contest, authority, lifecycle = authorization_locked(connection, link['identity'])
    issue = authorization_issue(work, decision, issuer_name, authority)
    if issue:
        return issue, existing_contest
    if lifecycle in ('suspended', 'cancelled', 'finalized'):
        return 'authorization_lifecycle_requires_review', existing_contest
    if existing_contest is not None and existing_contest != contest:
        return 'authorization_conflicting_opening_anchor', existing_contest
    if connection.execute('''SELECT 1 FROM public.dentro_iaia_daily_edition_outbox
        WHERE contest_id=%s''', (contest,)).fetchone():
        return 'authorization_multiple_opening_allocations', contest
    result = publish_act(connection, opening_evidence(work, decision, authority), contest_id=contest)
    return result.get('reason') if result['status'] == 'pending' else None, contest
