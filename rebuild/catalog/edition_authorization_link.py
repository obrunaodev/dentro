"""Recognize narrowly proved full-authorization fulfilment in an original DOU edital."""

from datetime import date
import re

from psycopg.types.json import Jsonb

from rebuild.blind.handoff_html import dates, normalized
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.institutions.source import canonical, digest
from .act_delivery import publish_act


# The DOU identifier is scoped to the authority in its exact publication hierarchy.
_MGI = 'Ministério da Gestão e da Inovação em Serviços Públicos/Gabinete da Ministra'
_MGI_ID = 'institution:' + digest(canonical(['dou-issuer-v1', normalized(_MGI)]))
_MGI_PORTARIA = r'portaria[ /](?:mgi|gm/mgi) n\s*[º°o.]{0,3}\s*'
_LINK = re.compile(r'\b(?:em cumprimento|em atendimento) (?:a|da) (?:autorizacao concedida pela )?'
                   + _MGI_PORTARIA + r'(?P<number>[0-9.]{1,13}), de (?P<date>\d{1,2} de [a-z]+ de \d{4})')
_MGI_NUMBERED = re.compile(r'\b' + _MGI_PORTARIA + r'[0-9]')
_AUTHORIZATION_CONTEXT = re.compile(r'\b(?:autoriza\w+|em cumprimento|em atendimento)\b')
_ALL = re.compile(r'^,? para (?:a realizacao deste concurso publico e )?o provimento d[ae] '
                  r'totalidade d(?:os cargos|as vagas) autorizad(?:os|as)\b')
_AMBIGUOUS_ALLOCATION = re.compile(r'\b(?:parcial(?:mente)?|apenas|parte d[ao]s?|exclusivamente|etapa)\b')
_SCAN_LIMIT = 20000


def derive(article_text, prove):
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
    if all_scope is None:
        return {'status': 'held', 'reason': 'authorization_allocation_unresolved'}
    end = cite.end() + all_scope.end()
    if _AMBIGUOUS_ALLOCATION.search(text[max(0, cite.start() - 160):end + 160]):
        return {'status': 'held', 'reason': 'authorization_allocation_unresolved'}
    number = cite['number']
    if not re.fullmatch(r'(?:[0-9]{1,8}|[0-9]{1,3}(?:\.[0-9]{3}){1,2})', number):
        return {'status': 'held', 'reason': 'authorization_reference_invalid'}
    try:
        signed_on, = dates(cite['date'])
        literal = text[cite.start():end]
        proof = prove(literal, 1, role=False)
    except ValueError:
        return {'status': 'held', 'reason': 'authorization_reference_unverified'}
    identity = {'issuer_id': _MGI_ID, 'kind': 'portaria', 'identifier': str(int(number.replace('.', ''))),
                'signed_on': signed_on}
    return {'status': 'verified', 'identity': identity, 'proof': proof, 'literal': literal}


def _authorization_locked(connection, identity):
    row = connection.execute('''SELECT a.contest_id,s.snapshot,current.snapshot->>'lifecycle'
        FROM public.dentro_iaia_official_act_contest a
        JOIN public.dentro_iaia_official_act_snapshot s ON (s.contest_id,s.revision)=(a.contest_id,a.first_revision)
        JOIN LATERAL (SELECT snapshot FROM public.dentro_iaia_official_act_snapshot
            WHERE contest_id=a.contest_id ORDER BY revision DESC LIMIT 1) current ON true
        WHERE a.act_key=%s AND a.identity=%s FOR UPDATE OF a''',
        (act_key(identity), Jsonb(identity))).fetchone()
    if row is None:
        return None, None, None
    contest, snapshot, lifecycle = row
    original = next((act for act in snapshot['acts'] if act['identity'] == identity), None)
    return contest, original, lifecycle


def _opening_evidence(work, decision, authorization):
    review = work['approval']['review']
    candidate = work['candidate']
    link = decision['authorization_link']
    return dict(identity=dict(issuer_id=review['issuer_id'], kind='edital', identifier=str(decision['number']),
                              signed_on=decision['signed_on']),
                references=[authorization['identity']], beneficiary=authorization['beneficiary'],
                lifecycle='edital_published', published_on=candidate['date'],
                source=dict(url=candidate['gazette_url'], document_digest=work['manifest']['document_digest'],
                            proof_id=digest(canonical([decision['review_digest'], link]))),
                facts={'it_status': 'unresolved', 'workplace_ufs': None,
                       'authorization_locator': link})


def link_opening(connection, work, decision, issuer_name, existing_contest):
    """Queue verified fulfillment only when scope and beneficiary match the exact authorization."""
    link = decision.get('authorization_link')
    if link is None:
        return None, existing_contest
    if link['status'] == 'held':
        return link['reason'], existing_contest
    signed = decision['signed_on']
    if signed is None or date.fromisoformat(signed) < date.fromisoformat(link['identity']['signed_on']):
        return 'authorization_opening_signed_date_unresolved', existing_contest
    contest, authority, lifecycle = _authorization_locked(connection, link['identity'])
    if authority is None or authority['lifecycle'] != 'authorized':
        return 'authorization_reference_unassigned', existing_contest
    if lifecycle in ('suspended', 'cancelled', 'finalized'):
        return 'authorization_lifecycle_requires_review', existing_contest
    if work['candidate']['date'] < authority['published_on']:
        return 'authorization_opening_predates_publication', existing_contest
    if normalized(authority['beneficiary']['name']) != normalized(issuer_name):
        return 'authorization_beneficiary_unverified', existing_contest
    if existing_contest is not None and existing_contest != contest:
        return 'authorization_conflicting_opening_anchor', existing_contest
    if connection.execute('''SELECT 1 FROM public.dentro_iaia_daily_edition_outbox
        WHERE contest_id=%s''', (contest,)).fetchone():
        return 'authorization_multiple_opening_allocations', contest
    result = publish_act(connection, _opening_evidence(work, decision, authority), contest_id=contest)
    return result.get('reason') if result['status'] == 'pending' else None, contest
