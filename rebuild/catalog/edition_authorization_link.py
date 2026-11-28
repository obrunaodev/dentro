"""Recognize narrowly proved full-authorization fulfilment in an original DOU edital."""

from datetime import date
import re

from psycopg.types.json import Jsonb

from rebuild.core.text import dates, normalized
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.core.encoding import canonical, digest
from rebuild.catalog.act_delivery import publish_act
from rebuild.catalog.edition_full_allocation import career_label, derive_allocation, reviewed_workplace_facts
from rebuild.catalog.edition_opening_policy import _agency_key


# The DOU identifier is scoped to the authority in its exact publication hierarchy.
_MGI = 'Ministério da Gestão e da Inovação em Serviços Públicos/Gabinete da Ministra'
_MGI_ID = 'institution:' + digest(canonical(['dou-issuer-v1', normalized(_MGI)]))
_ACT_CITATION = (
    r'(?P<kind>portaria|resolucao|ato|decreto|deliberacao|decisao)'
    r'(?:(?:/| d[aeo] )(?P<issuer>[a-z][a-z0-9 /.-]{0,119}?)| (?P<ministry>mgi|gm/mgi))?'
    r' n\s*[º°o.]{0,3}\s*(?P<number>[0-9.]{1,13}(?:/[0-9]{4})?)'
)
_LINK = re.compile(r'\b(?:(?:em cumprimento|em atendimento) (?:a|da) (?:autorizacao concedida pel[ao] )?|'
                   r'tendo em vista a autorizacao por meio d[ae] )'
                   + _ACT_CITATION + r', de (?P<date>\d{1,2} de [a-z]+ de \d{4})')
_COLLECTIVE_INTRO = re.compile(r'\btendo em vista as autorizacoes concedidas por meio d[ae] ')
_DATED_CITATION = re.compile(_ACT_CITATION + r', de (?P<date>\d{1,2} de [a-z]+ de \d{4})')
_CITATION_SEPARATOR = re.compile(r'(?:, e |, |; | e )')
_COLLECTIVE_OPENING = re.compile(
    r'\bresolve (?:divulgar|tornar publica) a abertura das inscricoes\b.{0,350}\bconcurso publico\b'
)
_NUMBERED = re.compile(r'\b' + _ACT_CITATION)
_AUTHORIZATION_CONTEXT = re.compile(r'\b(?:autoriza\w+|em cumprimento|em atendimento)\b')
_ALL = re.compile(r'^,? para (?:a realizacao deste concurso publico e )?o provimento d[ae] '
                  r'totalidade d(?:os cargos|as vagas) autorizad(?:os|as)\b')
_AMBIGUOUS_ALLOCATION = re.compile(
    r'\b(?:parcial(?:mente)?|apenas|parte d[ao]s?|exclusivamente|etapa)\b|'
    r'\b[0-9]{1,2}\s*/\s*[0-9]{1,2}\s+d[aeo]s?\s+(?:cargos|vagas)\b'
)
_SCAN_LIMIT = 20000


def _citation(cite):
    number, sep, year = cite['number'].partition('/')
    if not re.fullmatch(r'(?:[0-9]{1,8}|[0-9]{1,3}(?:\.[0-9]{3}){1,2})', number):
        raise ValueError('Authorization reference number is not printed unambiguously')
    signed_on, = dates(cite['date'])
    serial = int(number.replace('.', ''))
    if serial == 0:
        raise ValueError('Authorization serial must be positive')
    return {'kind': cite['kind'], 'identifier': str(serial) + sep + year, 'signed_on': signed_on}


def _source_identity(cite, citation):
    issuer = cite['issuer'] or cite['ministry']
    if cite['kind'] == 'portaria' and issuer in ('mgi', 'gm/mgi'):
        return {**citation, 'issuer_id': _MGI_ID}
    return None


def cited_authorization(article_text):
    """Find the one exact authorization named in an already reviewed opening declaration."""
    refs = list(_LINK.finditer(normalized(article_text[:_SCAN_LIMIT])))
    if len(refs) != 1:
        return None
    try:
        return _source_identity(refs[0], _citation(refs[0]))
    except ValueError:
        return None


def collective_authorizations(article_text):
    """Read a complete explicit list of MGI authorizations from an opening preamble."""
    text = normalized(article_text[:_SCAN_LIMIT])
    introductions = list(_COLLECTIVE_INTRO.finditer(text))
    if len(introductions) != 1:
        return None
    start = offset = introductions[0].end()
    identities = []
    while cite := _DATED_CITATION.match(text, offset):
        try:
            identity = _source_identity(cite, _citation(cite))
        except ValueError:
            return None
        if identity is None or identity in identities or len(identities) == 16:
            return None
        identities.append(identity)
        offset = cite.end()
        separator = _CITATION_SEPARATOR.match(text, offset)
        if separator is None or not _DATED_CITATION.match(text, separator.end()):
            break
        offset = separator.end()
    # A malformed trailing citation must not turn part of the list into a complete proof.
    remainder = text[offset:offset + 1500]
    declaration = _COLLECTIVE_OPENING.search(remainder)
    preamble_tail = remainder[:declaration.start()] if declaration is not None else ''
    if (len(identities) < 2 or declaration is None
            or re.search(r'\bportaria\b', preamble_tail)):
        return None
    return identities, text[start:offset]


def derive(article_text, prove, *, reviewed_role=None, citation_page=1):
    """Prove an explicit authorization fulfillment using owned printed words."""
    text = normalized(article_text[:_SCAN_LIMIT])
    if collective := collective_authorizations(article_text):
        identities, literal = collective
        try:
            proof = prove(literal, citation_page, role=False)
        except ValueError:
            return {'status': 'held', 'reason': 'authorization_reference_unverified'}
        # Carry the complete proof to the writer that owns collective reconciliation.
        return {'status': 'held', 'reason': 'collective_authorization_requires_reconciliation',
                'identities': identities, 'literal': literal, 'proof': proof}
    indications = list(_LINK.finditer(text))
    contextual = [ref for ref in _NUMBERED.finditer(text)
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
        citation = _citation(cite)
        literal = text[cite.start():end]
        proof = prove(literal, citation_page, role=False)
    except ValueError:
        return {'status': 'held', 'reason': 'authorization_reference_unverified'}
    identity = _source_identity(cite, citation)
    if identity is None:
        result = {'status': 'unbound', 'citation': {**citation, 'issuer': cite['issuer']}}
    else:
        result = {'status': 'verified', 'identity': identity}
    result.update(proof=proof, literal=literal)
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


def _cited_issuer(identity, registry_name, facts, claimed):
    if registry_name is not None and normalized(registry_name) == claimed:
        return True
    hierarchy = facts.get('official_issuer')
    return (isinstance(hierarchy, str)
            and identity == 'institution:' + digest(canonical(['dou-issuer-v1', normalized(hierarchy)]))
            and claimed in {normalized(part) for part in hierarchy.split('/')})


def bind_citation(connection, link, opening_issuer):
    """Resolve a proved citation to one recorded authorized act and exact beneficiary."""
    citation = link['citation']
    identity = {key: citation[key] for key in ('kind', 'identifier', 'signed_on')}
    rows = connection.execute('''SELECT a.identity, current.snapshot, i.name
        FROM public.dentro_iaia_official_act_contest a
        JOIN LATERAL (SELECT snapshot FROM public.dentro_iaia_official_act_snapshot
            WHERE contest_id=a.contest_id ORDER BY revision DESC LIMIT 1) current ON true
        LEFT JOIN public.dentro_iaia_institution i
          ON i.institution_id=a.identity->>'issuer_id'
          AND i.provenance_kind IN ('directory_member','first_party_self_description')
        WHERE a.identity @> %s ORDER BY a.act_key LIMIT 33''', (Jsonb(identity),)).fetchall()
    if len(rows) > 32:
        return None, 'authorization_reference_ambiguous'
    matches = []
    issuer = citation['issuer']
    for candidate, snapshot, name in rows:
        act = next((act for act in snapshot['acts'] if act['identity'] == candidate), None)
        if act is None or act['lifecycle'] != 'authorized' or act['beneficiary']['institution_id'] != opening_issuer:
            continue
        issuer_id = candidate['issuer_id']
        if (issuer is None and issuer_id == opening_issuer
                or issuer is not None and _cited_issuer(issuer_id, name, act['facts'], issuer)):
            matches.append(candidate)
    if len(matches) != 1:
        return None, 'authorization_reference_ambiguous' if matches else 'authorization_reference_unassigned'
    return {**link, 'status': 'verified', 'identity': matches[0]}, None


def authorization_scope_digest(authorization):
    """Bind an opening's review to its exact effective authorization material."""
    return digest(canonical([authorization['identity'], authorization['published_on'],
                             authorization['source']['document_digest'], authorization['facts'].get('authorized_roles')]))


def opening_evidence(work, decision, authorization, *, institution_scope=None, city_facts=None):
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
                       'authorized_scope_digest': authorization_scope_digest(authorization),
                       **(city_facts or {})})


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
    if 'citation' in link:
        if authority['beneficiary']['institution_id'] != work['approval']['review']['issuer_id']:
            return 'authorization_beneficiary_unverified'
    elif _agency_key(authority['beneficiary']['name']) != _agency_key(issuer_name):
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


def _link_collective(connection, work, decision, issuer_name, existing_contest):
    link = decision['authorization_link']
    review = work['approval']['review']
    identity = review['issuer_id']
    signed = decision['signed_on']
    if work['source'] != 'dou' or signed is None:
        return 'collective_opening_identity_unverified', existing_contest
    binding = {'issuer_id': identity, 'kind': 'edital', 'identifier': str(decision['number']), 'signed_on': signed}
    evidence = dict(identity=binding, references=[], lifecycle='edital_published',
                    published_on=work['candidate']['date'],
                    beneficiary={'institution_id': identity, 'name': issuer_name, 'level': 'federal',
                                 'power': 'executive', 'jurisdiction_uf': None, 'jurisdiction_city': None},
                    source={'url': work['candidate']['gazette_url'],
                            'document_digest': work['manifest']['document_digest'],
                            'proof_id': digest(canonical([decision['review_digest'], link]))},
                    facts={'collective_authorizations': link['identities']})
    result = publish_collective(connection, evidence, contest_id=existing_contest)
    return (result['reason'], existing_contest) if result['status'] == 'pending' else (None, result['contest_id'])


def publish_collective(connection, evidence, *, contest_id=None):
    """Claim every exact authorization in the caller's publishing transaction."""
    opening = act_key(evidence['identity'])
    members = sorted(map(act_key, evidence['facts']['collective_authorizations']))
    # Lock in act order before publishing so conflicting openings cannot both allocate outbox events.
    for member in members:
        connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,1313121))', (member,))
        ownership = connection.execute('''SELECT opening_key FROM public.dentro_iaia_collective_authorization
            WHERE act_key=%s''', (member,)).fetchone()
        if ownership is not None and ownership[0] != opening:
            return {'status': 'pending', 'reason': 'collective_authorization_conflicting_opening'}
    result = publish_act(connection, evidence, contest_id=contest_id)
    if result['status'] != 'pending':
        connection.execute('''INSERT INTO public.dentro_iaia_collective_authorization (act_key,opening_key)
            SELECT unnest(%s::text[]),%s ON CONFLICT DO NOTHING''', (members, opening))
    return result


def link_opening(connection, work, decision, issuer_name, existing_contest):
    """Queue verified fulfillment only when scope and beneficiary match the exact authorization."""
    link = decision.get('authorization_link')
    if link is None:
        return None, existing_contest
    if link['status'] == 'held':
        if link['reason'] == 'collective_authorization_requires_reconciliation':
            return _link_collective(connection, work, decision, issuer_name, existing_contest)
        return link['reason'], existing_contest
    if link['status'] == 'unbound':
        link, issue = bind_citation(connection, link, work['approval']['review']['issuer_id'])
        if issue:
            return issue, existing_contest
        decision = {**decision, 'authorization_link': link}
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
    cities = reviewed_workplace_facts(connection, link.get('allocation', {}), decision['role'])
    result = publish_act(connection, opening_evidence(work, decision, authority, city_facts=cities), contest_id=contest)
    return result.get('reason') if result['status'] == 'pending' else None, contest
