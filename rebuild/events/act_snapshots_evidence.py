"""Validate exact identifiers and bounded evidence passed by official source adapters."""

from datetime import date
import re

from rebuild.events.lifecycle_document_scope import is_amendment, is_opening
from rebuild.events.historical_it_evidence import validate_history_it
from rebuild.events.homologation_scope import homologation_scope
from rebuild.core.encoding import canonical, digest
from rebuild.core.urls import source_url

LIFECYCLES = (
    'preparatory', 'authorized', 'committee_formed', 'banca_selected', 'edital_published',
    'registration_open', 'registration_closed', 'suspended', 'cancelled', 'finalized',
)
IT_STATUSES = ('unresolved', 'eligible', 'ineligible')
UFS = frozenset('11 12 13 14 15 16 17 21 22 23 24 25 26 27 28 29 31 32 33 35 41 42 43 50 51 52 53'.split())
HEX = r'[0-9a-f]{64}'
MAX_ROLE_WORKPLACES = 256
MAX_ACT_BYTES = 16 * 1024
MAX_WORKPLACE_ACT_BYTES = 48 * 1024


def _fields(value, expected):
    if not isinstance(value, dict) or value.keys() != set(expected.split()):
        raise ValueError('Unexpected official act evidence fields')


def _text(value, max_length):
    if not isinstance(value, str) or not 1 <= len(value) <= max_length or value != value.strip():
        raise ValueError('Expected bounded official act text')
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError('Control characters in official act identity')


def _pattern(value, pattern):
    if not isinstance(value, str) or not re.fullmatch(pattern, value, flags=re.ASCII):
        raise ValueError('Invalid official act identifier or locator')


def _date(value):
    _pattern(value, r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
    return date.fromisoformat(value)


def act_key(identity):
    """Address an act by its validated official issuer, kind, printed identifier and signed date."""
    _fields(identity, 'issuer_id kind identifier signed_on')
    _pattern(identity['issuer_id'], 'institution:' + HEX)
    _text(identity['kind'], 48)
    _text(identity['identifier'], 200)
    _date(identity['signed_on'])
    return digest(canonical(identity))


def _beneficiary(value):
    _fields(value, 'institution_id name level power jurisdiction_uf jurisdiction_city')
    _pattern(value['institution_id'], 'institution:' + HEX)
    _text(value['name'], 160)
    if value['level'] not in (None, 'federal', 'state', 'municipal'):
        raise ValueError('Unknown government level')
    if value['power'] not in (None, 'executive', 'legislative', 'judiciary', 'independent'):
        raise ValueError('Unknown government power')
    uf, city = value['jurisdiction_uf'], value['jurisdiction_city']
    if uf is not None:
        _pattern(uf, r'[0-9]{2}')
        if uf not in UFS:
            raise ValueError('Unknown jurisdiction UF')
    if city is not None:
        _pattern(city, r'[0-9]{7}')
        if uf != city[:2]:
            raise ValueError('Jurisdiction city differs from jurisdiction UF')


def _facts(value):
    if not isinstance(value, dict):
        raise ValueError('Expected official act facts object')
    if value.get('it_status', 'unresolved') not in IT_STATUSES:
        raise ValueError('Unknown IT status')
    if 'organizer' in value:
        _organizer(value['organizer'])
    ufs = value.get('workplace_ufs')
    if ufs is not None and (not isinstance(ufs, list) or not 1 <= len(ufs) <= len(UFS)
                            or any(not isinstance(uf, str) or uf not in UFS for uf in ufs)
                            or len(set(ufs)) != len(ufs)):
        raise ValueError('Expected distinct official workplace UFs')
    cities = value.get('workplace_cities')
    city_limit = MAX_ROLE_WORKPLACES if 'role_workplaces' in value else 100
    if cities is not None and (not isinstance(cities, list) or not 1 <= len(cities) <= city_limit
                               or any(not isinstance(city, str) or not re.fullmatch(r'[0-9]{7}', city)
                                      or city[:2] not in UFS or ufs is not None and city[:2] not in ufs
                                      for city in cities)
                               or len(set(cities)) != len(cities)):
        raise ValueError('Expected distinct official workplace municipalities')


def _role_workplaces(rows, evidence):
    if not (is_opening(evidence) or is_amendment(evidence)):
        raise ValueError('Workplaces require current opening or amendment evidence')
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROLE_WORKPLACES:
        raise ValueError('Expected bounded role workplace rows')
    cities = evidence['facts'].get('workplace_cities') or []
    seen = set()
    for row in rows:
        if isinstance(row, dict) and ('specialty' in row or 'region' in row):
            _fields(row, 'code title it city specialty region')
            _text(row['specialty'], 120)
            _text(row['region'], 120)
        else:
            _fields(row, 'code title it city')
        _pattern(row['code'], r'(?:[1-9][0-9]{0,3}|title-[a-f0-9]{64})')
        _text(row['title'], 160)
        _pattern(row['city'], r'[0-9]{7}')
        key = row['code'], row['city']
        if type(row['it']) is not bool or row['city'] not in cities or key in seen:
            raise ValueError('Invalid or repeated role workplace')
        seen.add(key)
    if len(cities) > 100 and set(cities) != {row['city'] for row in rows}:
        raise ValueError('Expanded workplace municipalities require role evidence for every city')


def _organizer(value):
    stage = value.get('stage') if isinstance(value, dict) else None
    if stage not in ('organizer_selected', 'contract_signed'):
        raise ValueError('Unknown organizer evidence stage')
    _fields(value, 'name stage' if stage == 'organizer_selected' else 'name stage roles scope_source_url')
    _text(value['name'], 200)
    if stage == 'organizer_selected':
        return
    source_url(value['scope_source_url'])
    roles = value['roles']
    if not isinstance(roles, list) or not 1 <= len(roles) <= 8:
        raise ValueError('Signed organizer contract requires scoped roles')
    for role in roles:
        _fields(role, 'title vacancies')
        _text(role['title'], 100)
        if type(role['vacancies']) is not int or not 1 <= role['vacancies'] <= 99999:
            raise ValueError('Invalid organizer role vacancy count')
    if len({role['title'].casefold() for role in roles}) != len(roles):
        raise ValueError('Repeated organizer contract role')


def _collective_findings(evidence):
    facts = evidence['facts']
    findings = facts['collective_authorization_evidence']
    members = {act_key(item) for item in facts.get('collective_authorizations', ())}
    if not isinstance(findings, list) or not 1 <= len(findings) <= len(members):
        raise ValueError('Invalid collective authorization findings')
    seen = set()
    for item in findings:
        _fields(item, 'authorization scope organs status url published_on document_digest')
        key = act_key(item['authorization'])
        if key not in members or key in seen or item['status'] != 'incorporated_in_opening':
            raise ValueError('Collective finding must belong to an exact cited authorization')
        seen.add(key)
        organs = item['organs']
        scope = item['scope']
        if (scope not in ('employer','multiple','responsible') or not isinstance(organs,list)
                or not (2 <= len(organs) <= 32 if scope == 'multiple' else len(organs) == 1)):
            raise ValueError('Invalid collective authorization beneficiaries')
        for name in organs:
            _text(name,160)
        if len(set(organs)) != len(organs):
            raise ValueError('Repeated collective authorization beneficiary')
        source_url(item['url'])
        if not re.fullmatch(r'https://www\.in\.gov\.br/web/dou/-/[^?#]+', item['url']):
            raise ValueError('Collective authorization finding requires an original DOU article')
        _pattern(item['document_digest'],HEX)
        if not _date(item['authorization']['signed_on']) <= _date(item['published_on']) <= _date(evidence['published_on']):
            raise ValueError('Collective authority publication date does not support the opening')


def _role_homologation(facts):
    result = facts['role_homologation']
    _fields(result, 'verified total complete gap_count report_digest')
    verified,total,gaps = (result[key] for key in ('verified','total','gap_count'))
    if ('collective_authorizations' not in facts or any(type(n) is not int for n in (verified,total,gaps))
            or not 0 <= verified <= total <= 5000 or not 0 <= gaps <= 10000
            or type(result['complete']) is not bool or result['complete'] != (0 < total == verified and gaps == 0)):
        raise ValueError('Invalid collective role coverage')
    _pattern(result['report_digest'],HEX)


def collective_closure_allowed(acts):
    """Require complete role reconciliation for every documented collective opening."""
    return all(act['facts'].get('role_homologation', {}).get('complete') is True
               for act in acts if 'collective_authorizations' in act['facts'])


def collective_lifecycle(stage, acts):
    """Close a collective opening once its verified allocation inventory is complete."""
    if (stage in ('edital_published', 'registration_open', 'registration_closed')
            and any('collective_authorizations' in act['facts'] for act in acts)
            and collective_closure_allowed(acts)):
        return 'finalized'
    return stage


def _whole_homologation(act):
    proof = act['facts']['whole_homologation']
    _fields(proof, 'basis opening_document act_document proof_digest')
    for field in ('opening_document', 'act_document', 'proof_digest'):
        _pattern(proof[field], HEX)
    party, identity, refs = act['beneficiary'], act['identity'], act['references']
    if (proof['basis'] not in ('operative_declaration', 'all_opening_roles')
            or proof['act_document'] != act['source']['document_digest']
            or identity['kind'] != 'publicacao' or act['lifecycle'] is not None
            or party['level'] != 'municipal' or party['power'] not in ('legislative', 'executive')
            or party['jurisdiction_city'] is None or identity['issuer_id'] != party['institution_id']
            or len(refs) != 1 or refs[0]['kind'] != 'edital' or refs[0]['issuer_id'] != identity['issuer_id']
            or refs[0]['signed_on'] > identity['signed_on']):
        raise ValueError('Whole homologation requires a verified municipal publication and its cited opening')


def homologations_match_openings(acts):
    """Bind each homologation finding to the exact earlier opening bytes in this contest."""
    for act in acts:
        if 'whole_homologation' in act['facts']:
            proof = act['facts']['whole_homologation']
            opening = next((other for other in acts if other['identity'] == act['references'][0]), None)
            if (opening is None or opening['lifecycle'] != 'edital_published'
                    or opening['source']['document_digest'] != proof['opening_document']
                    or opening['beneficiary'] != act['beneficiary'] or opening['published_on'] > act['published_on']):
                return False
            if any(other is not act and (other['source']['url'] == act['source']['url']
                       or other['source']['document_digest'] == proof['act_document']) for other in acts):
                return False
    return True


def preserves_homologation(before, after):
    """Allow a finding to enrich its original act exactly once without rewriting that publication."""
    if not any('whole_homologation' in act['facts'] for act in (before, after)):
        return True
    return (all(before[key] == after[key] for key in before if key != 'facts')
            and all(key in after['facts'] and after['facts'][key] == value for key, value in before['facts'].items()))


def effective_lifecycle(act):
    """Read the documented stage including subsequent verification of the same publication."""
    return 'finalized' if 'whole_homologation' in act['facts'] else act['lifecycle']


def chronology(act):
    """Order stages by publication and signature dates, resolving same-day ties by stage."""
    stage = effective_lifecycle(act)
    return act['published_on'], act['identity']['signed_on'], LIFECYCLES.index(stage) if stage is not None else -1


def validate_evidence(evidence):
    """Validate evidence shape, returning its exact key and sorted explicit reference keys."""
    _fields(evidence, 'identity references beneficiary lifecycle published_on source facts')
    key = act_key(evidence['identity'])
    if not isinstance(evidence['references'], list) or len(evidence['references']) > 16:
        raise ValueError('Expected bounded explicit reference list')
    refs = sorted(act_key(reference) for reference in evidence['references'])
    if key in refs or len(set(refs)) != len(refs):
        raise ValueError('Official act references itself or repeats a reference')
    _beneficiary(evidence['beneficiary'])
    if evidence['lifecycle'] not in (*LIFECYCLES, None):
        raise ValueError('Unsupported official act lifecycle')
    if _date(evidence['published_on']) < _date(evidence['identity']['signed_on']):
        raise ValueError('Official publication predates the act')
    source = evidence['source']
    _fields(source, 'url document_digest proof_id')
    source_url(source['url'])
    _pattern(source['document_digest'], HEX)
    _pattern(source['proof_id'], HEX)
    facts = evidence['facts']
    _facts(facts)
    if 'whole_homologation' in facts:
        _whole_homologation(evidence)
    if 'role_workplaces' in facts:
        _role_workplaces(facts['role_workplaces'], evidence)
    clause = facts.get('official_clause')
    if (effective_lifecycle(evidence) == 'finalized' and isinstance(clause, str)
            and homologation_scope(clause) == 'partial'):
        raise ValueError('A scoped homologation cannot close the entire concurso')
    if 'collective_authorizations' in facts:
        members = facts['collective_authorizations']
        if (evidence['identity']['kind'] != 'edital' or evidence['lifecycle'] != 'edital_published'
                or not isinstance(members, list) or not 2 <= len(members) <= 16
                or len({act_key(member) for member in members}) != len(members)
                or any(member['kind'] != 'portaria' or member['signed_on'] > evidence['identity']['signed_on']
                       for member in members)):
            raise ValueError('Invalid collective opening authorization evidence')
    if 'collective_authorization_evidence' in facts:
        _collective_findings(evidence)
    if 'role_homologation' in facts:
        _role_homologation(facts)
    if 'organizer' in facts and (evidence['lifecycle'] != 'banca_selected' or not refs):
        raise ValueError('Organizer evidence requires an anchored banca selection')
    if 'history_it' in facts:
        authorized_year = int(evidence['published_on'][:4])
        rows = validate_history_it(facts['history_it'])
        if evidence['lifecycle'] != 'authorized' or any(row['exam_year'] > authorized_year for row in rows):
            raise ValueError('Historical IT roles require a subsequent authorized contest')
    # Keep the original budget for unrelated evidence even in a large workplace act.
    without_workplaces = {k:v for k,v in facts.items() if k not in ('role_workplaces','workplace_cities')}
    limit = MAX_WORKPLACE_ACT_BYTES if 'role_workplaces' in facts else MAX_ACT_BYTES
    if (len(canonical(evidence)) > limit
            or len(canonical({**evidence, 'facts':without_workplaces})) > MAX_ACT_BYTES):
        raise ValueError('Official act evidence exceeds the retained size limit')
    return key, refs


def material(evidence):
    """Identify material evidence independently of repeat capture receipts."""
    source = evidence['source']
    return {**evidence, 'references': sorted(evidence['references'], key=act_key),
            'source': {'url': source['url'], 'document_digest': source['document_digest']}}
