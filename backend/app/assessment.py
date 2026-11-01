"""Classify collected evidence conservatively and retain the reasons for uncertainty."""
import hashlib
import json
import re
import unicodedata
from datetime import date
from urllib.parse import urlparse

from .domain import Opportunity, publication_category
from .evidence_text import (document_passages, governing_regime, governing_workplace,
                            opening_document, vacancy_context, workplace_locations, employment_passages, role_is_job)
from .notice_details import summarize_notice, document_notice_matches, notice_issuer, notice_identifier
from .lifecycle import lifecycle_for_observation
from .research_context import context_for_observation, interest_pattern, shared_classification_observation
from .notice_evidence import supporting_notice_documents, reconcile_notice_fields
from .publication_geography import issuer_geography
from .document_quality import validated_publication_evidence

ASSESSMENT_VERSION = 13


PATTERNS = {
    'selection_kind': r'\bconcurso publico\b',
    'statutory': r'\b(?:regime (?:juridico )?estatutario|servidores? estatutarios?)\b',
    'clt': r'\b(?:regime celetista|regime (?:da )?clt|consolidacao das leis do trabalho|regid[oa]s? pela clt)\b',
    'workplace': r'\b(?:lotacao|loca(?:l|is) de (?:trabalho|exercicio)|vagas? (?:para|em))\b.{0,240}',
}


def normalized(text):
    letters = ''.join(char for char in unicodedata.normalize('NFKD', text.casefold())
                      if not unicodedata.combining(char))
    return ' '.join(letters.split())


def referenced_passages(observation, document):
    """Keep source locations attached to every literal classifier input."""
    passages = document_passages(document)
    if passages:
        return passages
    for entry in document.get('evidence', []):
        if isinstance(entry.get('passage'), str) and entry['passage'].strip():
            passages.append({'passage': entry['passage'], 'source_url': document['url'],
                             'page': entry.get('page'), **{key: document[key] for key in ('sheet', 'row') if key in document}})
    return passages


def authorization_row(observation):
    """Recognize a bound row only when its configured source declares authorization data."""
    definition = observation.get('source_definition', {})
    if not isinstance(definition, dict):
        raise ValueError('Invalid source definition')
    return (definition.get('role') == 'authorization' and isinstance(observation.get('workbook_url'), str)
            and observation.get('sheet') is not None and observation.get('row') is not None)


def jurisdiction_evidence(observation, document=None):
    """Use issuer evidence and declared source scope independently of the source identifier."""
    issuer = notice_issuer(document) if document is not None else None
    if issuer is not None and re.search(r'\b(?:prefeitura|municipio|municipal)\b', normalized(issuer['name'])):
        return 'municipal'
    if issuer is not None:
        name = normalized(issuer['name'])
        if re.search(r'\b(?:federal|tribunal regional|da uniao)\b', name):
            return 'federal'
        if re.search(r'\b(?:estadual|estado (?:de|do|da))\b', name):
            return 'state'
    definition = observation.get('source_definition', {})
    if not isinstance(definition, dict):
        raise ValueError('Invalid source definition')
    # A mixed gazette's publishing administration is not necessarily the act's issuer.
    scopes = [observation.get('geography')]
    if not definition.get('mixed_jurisdictions'):
        scopes.extend([definition.get('geography'), definition])
    for geography in scopes:
        if isinstance(geography, dict) and geography.get('jurisdiction') in ('federal', 'state', 'municipal'):
            return geography['jurisdiction']
    return None


def registration_deadline(passages):
    deadlines = set()
    evidence = []
    for passage in passages:
        text = normalized(passage['passage'])
        for registration in re.finditer(r'\binscri(?:cao|coes)\b', text):
            clause = text[max(0, registration.start() - 35):registration.start() + 500]
            local_start = registration.start() - max(0, registration.start() - 35)
            numbered = re.search(r'\b\d+\.\d+(?:\.\d+)*\s', clause[local_start:])
            if numbered:
                clause = clause[:local_start + numbered.start()]
            if re.search(r'\b(?:isencao|pagamento|taxa|cartao|recurso|deficiencia|laudo|resultado|imprimir)\b|posterior ao encerramento|primeiro dia util', clause):
                continue
            if not re.search(r'\b(?:ate|termino|encerramento|periodo|realizarao|abertas|das)\b', clause):
                continue
            parsed = _literal_dates(clause)
            ending = re.search(r'\b(?:ate|termino|encerramento)\b', clause)
            if len(parsed) == 1 and (ending is None or ending.start() > parsed[0][1]):
                continue
            if len(parsed) >= 2 and parsed[-1][0] < parsed[0][0]:
                continue
            if parsed:
                deadlines.add(parsed[-1][0])
                evidence.append(passage)
    return (next(iter(deadlines)), evidence) if len(deadlines) == 1 else (None, [])


def _literal_dates(text):
    months = ('janeiro', 'fevereiro', 'marco', 'abril', 'maio', 'junho', 'julho',
              'agosto', 'setembro', 'outubro', 'novembro', 'dezembro')
    pattern = r'\b(?:(\d{1,2})/(\d{1,2})/(\d{4})|(\d{1,2})\s+de\s+(' + '|'.join(months) + r')\s+de\s+(\d{4}))\b'
    parsed = []
    for match in re.finditer(pattern, text):
        numeric_day, numeric_month, numeric_year, named_day, named_month, named_year = match.groups()
        day = int(numeric_day or named_day)
        month = int(numeric_month) if numeric_month else months.index(named_month) + 1
        year = int(numeric_year or named_year)
        try:
            parsed.append((date(year, month, day).isoformat(), match.start()))
        except ValueError:
            return []
    return parsed


def _authorization_passages(passages):
    """Require an operative act authorizing a new contest, with literal source evidence."""
    start = r'(?:^|[.;:]\s*)(?:art\.?\s*\d+[oaº°]?\s*[.:-]?\s*)?'
    action = r'(?:fica[m]?\s+autorizad[oa]s?|autorizo|autorizar|autoriza)\s+'
    institution = (r'(?:(?:o|a|ao)\s+(?:ministerio|prefeitura|secretaria|tribunal|universidade|'
                   r'instituto|fundacao|autarquia|empresa|orgao|defensoria|assembleia|camara|'
                   r'procuradoria|policia|municipio|estado|uniao|administracao)\b[^.;:]{0,150}?\s+)?')
    purpose = r'(?:a\s+)?(?:realizacao|abertura|realizar|abrir|promover)\s+(?:(?:de|do|um)\s+)?concurso publico\b'
    matches = []
    for passage in passages:
        full_text = normalized(passage['passage'])
        if re.search(r'\brevoga|\bsem efeito\b|\bcancela(?:da|r|mento)?\b', full_text):
            continue
        lines = passage['passage'].splitlines()
        if any(re.search(start + action + institution + purpose, normalized(' '.join(lines[index:index + 5])))
               for index in range(len(lines))):
            matches.append(passage)
    return matches


def classify_document(observation, document, today):
    """Read role, employment, location and status facts from one complete evidence document."""
    passages = referenced_passages(observation, document)
    pattern = interest_pattern(observation, normalized)
    states = context_for_observation(observation).get('states', [])
    matches = {field: [p for p in passages if re.search(pattern, normalized(p['passage']))]
               for field, pattern in PATTERNS.items()}
    matches['role_status'] = [p for p in passages if role_is_job(p, pattern, normalized)]
    jurisdiction = jurisdiction_evidence(observation, document)
    framework = employment_passages(document, passages, normalized)
    matches['statutory'] = [p for p in framework if re.search(PATTERNS['statutory'], normalized(p['passage']))]
    matches['statutory'] += governing_regime(framework, normalized)
    matches['clt'] = [p for p in framework if re.search(PATTERNS['clt'], normalized(p['passage']))]
    text = '\n'.join(normalized(p['passage']) for p in passages)
    simplified = bool(re.search(r'\bprocesso seletivo simplificado\b|\bcontratacao temporaria\b', text))
    regime = ('statutory' if matches['statutory'] and not matches['clt'] else
              'clt' if matches['clt'] and not matches['statutory'] else 'unknown')
    locations = workplace_locations(matches['workplace'], states)
    global_place, global_evidence = governing_workplace(document, normalized, states)
    if global_place:
        locations.insert(0, global_place)
        matches['workplace'] += global_evidence
    deadline, deadline_evidence = registration_deadline(passages)
    authorization = _authorization_passages(passages)
    authorized_row = authorization_row(observation)
    # An opened edital and its registration period remain published even if they cite an authorization.
    opened_notice = opening_document(document, normalized) if document.get('pages') else document.get('kind') == 'edital' or deadline is not None
    status = ('closed' if deadline and deadline < today.isoformat() else 'published') if opened_notice else 'authorized' if authorization or authorized_row else 'published'
    fields = {'jurisdiction': jurisdiction,
              'status': status,
              'role_status': 'confirmed_it' if matches['role_status'] else 'unconfirmed',
              'workplace': '/'.join(dict.fromkeys(locations)) if locations else None,
              'regime': regime, 'selection_kind': 'simplified' if simplified else 'concurso' if matches['selection_kind'] else 'unknown',
              'registration_deadline': deadline}
    evidence = {key: value for key, value in matches.items() if value}
    if authorization:
        evidence['authorization'] = authorization
    if deadline_evidence:
        evidence['registration_deadline'] = deadline_evidence
    return fields, evidence


def _opening_pdf(document):
    return (document.get('kind') in ('edital', 'notice')
            and (document.get('media_type') == 'application/pdf'
                 or urlparse(document['url']).path.casefold().endswith('.pdf')))


def _document_review_reasons(observation, document, fields, evidence):
    missing = ['jurisdiction'] if not fields['jurisdiction'] else []
    isolated_row = authorization_row(observation) and document.get('sheet') and document.get('row')
    opening = opening_document(document, normalized)
    if (observation.get('source_definition', {}).get('role') == 'gazette'
            and not document.get('act_isolated') and not (_opening_pdf(document) and document.get('pages') and opening)):
        # Whole diary pages cannot establish one contest; a linked opening PDF can.
        missing.append('act_boundary')
    if not isolated_row and not _opening_pdf(document) and not document.get('act_isolated'):
        missing.append('single_contest_document')
    if document.get('review_only'):
        missing.append('full_official_document')
    if fields['selection_kind'] == 'unknown':
        missing.append('selection_kind')
    if fields['status'] != 'authorized':
        missing += [field for field in ('role_status', 'regime') if fields[field] in ('unconfirmed', 'unknown')]
        if evidence.get('role_status') and not any(vacancy_context(p, normalized) for p in evidence['role_status']):
            missing.append('role_context')
        if fields['jurisdiction'] == 'federal':
            states = context_for_observation(observation).get('states', [])
            if fields['workplace'] is None:
                missing.append('workplace')
            elif not governing_workplace(document, normalized, states)[0] and not any(
                    re.search(interest_pattern(observation, normalized), normalized(p['passage']))
                    for p in evidence.get('workplace', [])):
                missing.append('role_workplace_link')
        if document.get('pages') and not opening:
            missing.append('opening_notice')
    if document.get('relationship') == 'unassociated' or document_notice_matches(observation, document) is False:
        missing.append('contest_identity')
    return missing


def _partial_publication_requirements(document, fields, lifecycle):
    missing = []
    # A later accepted page must not impersonate the opening heading while page 1
    # is unreadable. Generic references to an older edital do not establish identity.
    issuer = notice_issuer(document)
    if not any(page['page'] == 1 for page in document['pages']) or not notice_identifier(document):
        missing.append('validated_notice_identity')
    if issuer is None or issuer['page'] not in (1, 2):
        missing.append('validated_notice_issuer')
    if fields['status'] != 'authorized' and (not lifecycle.get('registration_opens_at')
            or not lifecycle.get('registration_closes_at') or lifecycle.get('conflicts')):
        missing.append('validated_registration_period')
    return missing


def _field_evidence(document, fields, evidence, details, lifecycle):
    proofs = {key: value for key, value in evidence.items() if key in
              ('selection_kind', 'role_status', 'workplace', 'registration_deadline', 'authorization')}
    proofs['regime'] = evidence.get('statutory' if fields['regime'] == 'statutory' else 'clt', [])
    if details.get('issuer'):
        proofs['institution'] = [details['issuer']]
    if details.get('notice_id') and document.get('pages'):
        proofs['notice_identity'] = [{'source_url': document['url'], 'page': document['pages'][0]['page'],
                                      'value': details['notice_id']}]
    proofs['registration_period'] = [entry for name in ('registration_opening', 'registration_deadline')
                                      for entry in lifecycle['evidence'].get(name, [])]
    return proofs


def _document_assessment(observation, document, today, lifecycle_clock):
    fields, evidence = classify_document(observation, document, today)
    supporting = supporting_notice_documents(observation, document, normalized)
    facts = [classify_document(observation, entry, today) for entry in supporting]
    fields, evidence, conflicts = reconcile_notice_fields(fields, evidence, facts)
    missing = _document_review_reasons(observation, document, fields, evidence) + conflicts
    lifecycle = lifecycle_for_observation(observation, document, fields['status'],
                                           fields['registration_deadline'], lifecycle_clock)
    if document.get('publication_coverage'):
        missing += _partial_publication_requirements(document, fields, lifecycle)
    category = 'review'
    if not missing:
        candidate = Opportunity('', observation.get('title', ''), observation.get('institution') or '',
                                **{key: fields[key] for key in ('jurisdiction', 'status', 'role_status', 'workplace', 'regime', 'selection_kind')},
                                source_url=document['url'])
        category = publication_category(candidate)
    if observation.get('source_definition', {}).get('role') == 'history' or fields['selection_kind'] == 'simplified':
        category = 'excluded'
    # Display citations are bounded; classification reads every extracted page above.
    evidence = {key: list({(p['source_url'], p.get('page'), p['passage']): p for p in value}.values())[:4]
                for key, value in evidence.items()}
    details = (summarize_notice(observation, document, evidence, normalized)
               if (_opening_pdf(document) or document.get('act_isolated')) and opening_document(document, normalized) else None)
    if details is not None:
        if document.get('publication_coverage'):
            details['processing_coverage'] = document['publication_coverage']
        elif document.get('validation_policy') and type(document.get('validation', {}).get('total_pages')) is int:
            details['processing_coverage'] = {'status': 'complete', 'accepted_pages': len(document['pages']),
                                               'total_pages': document['validation']['total_pages']}
        details['field_evidence'] = _field_evidence(document, fields, evidence, details, lifecycle)
    if details is not None and supporting:
        details['supporting_documents'] = [{'url': entry['url'], 'sha256': entry.get('sha256')}
                                           for entry in supporting]
    return {'fields': fields, 'evidence': evidence, 'missing': missing,
            'unknown_fields': ['registration_deadline'] if fields['registration_deadline'] is None and fields['status'] != 'authorized' else [],
            'details': details,
            'lifecycle': lifecycle,
            'category': category, 'auto_publish': category in ('confirmed', 'unconfirmed'),
            'source_url': document['url'], 'version': ASSESSMENT_VERSION}


def _observation_documents(observation):
    supplied = observation.get('documents', [])
    if not isinstance(supplied, list) or any(not isinstance(document, dict) or not isinstance(document.get('url'), str) for document in supplied):
        raise ValueError('Invalid official observation documents')
    selected_url = observation.get('classification_document_url')
    if selected_url is not None and not isinstance(selected_url, str):
        raise ValueError('Invalid selected classification document')
    candidates = [validated_publication_evidence(doc) for doc in supplied
                  if (selected_url is None or doc['url'] == selected_url) and doc.get('status') in ('extracted', 'extracted_partial', 'waiting_vision', 'quarantined')
                  and doc.get('kind') not in ('exam', 'answer_key')]
    documents = list({doc['url']: doc for doc in candidates if doc is not None}.values())
    if authorization_row(observation):
        documents.append({'url': observation['workbook_url'], 'sheet': observation['sheet'], 'row': observation['row'],
                          'evidence': [{'passage': observation.get('excerpt', ''), 'page': None}]})
    if not documents and isinstance(observation.get('excerpt'), str) and observation['excerpt'].strip():
        documents.append({'url': observation['url'], 'review_only': True,
                          'evidence': [{'passage': observation['excerpt'], 'page': observation.get('page')}]})
    return documents


def assess_observation(source, observation, today=None):
    """Assess shared facts from an original notice and identity-bound official support."""
    if not isinstance(source, str) or not isinstance(observation, dict):
        raise ValueError('Invalid observation to classify')
    observation = shared_classification_observation(observation)
    definition = observation.get('source_definition', {})
    if not isinstance(definition, dict):
        raise ValueError('Invalid source definition')
    assessments = [_document_assessment(observation, document, date.today() if today is None else today, today)
                   for document in _observation_documents(observation)]
    if not assessments:
        return {'fields': {}, 'evidence': {}, 'missing': ['official_document'],
                'category': 'review', 'auto_publish': False, 'version': ASSESSMENT_VERSION}
    selected = min(assessments, key=lambda item: (not item['auto_publish'], 'opening_notice' in item['missing'], len(item['missing'])))
    selected['classification_reference'] = observation['classification_reference']
    geography = observation.get('geography', definition.get('geography'))
    if isinstance(geography, dict):
        details = dict(selected['details']) if selected.get('details') else {}
        geography = {key: geography[key] for key in ('jurisdiction', 'state', 'municipality_id') if key in geography}
        geography['jurisdiction'] = selected['fields']['jurisdiction']
        if selected['fields']['jurisdiction'] == 'federal':
            geography.pop('state', None)
            geography.pop('municipality_id', None)
        selected['details'] = {**details, 'geography': geography}
    issuer = (selected.get('details') or {}).get('issuer')
    if issuer:
        territory = issuer_geography(issuer, selected['fields']['jurisdiction'],
                                     context_for_observation(observation)['states'], normalized)
        if territory is not None:
            selected['details'] = {**selected['details'], 'geography': territory,
                                   'geography_evidence': {**issuer, 'method': 'official_issuer_ibge_match'}}
    if definition.get('branch') in ('executive', 'legislative', 'judiciary', 'independent'):
        selected['details'] = {**(selected.get('details') or {}), 'branch': definition['branch']}
    return selected


def observation_identity(source, observation):
    """Distinguish a canonical publication from separate rows sharing a workbook citation."""
    if not isinstance(source, str) or not isinstance(observation, dict) or not isinstance(observation.get('url'), str):
        raise ValueError('Invalid observation identity')
    identity = (source, observation['url'])
    if observation.get('workbook_url') == observation['url'] and observation.get('sheet') is not None and observation.get('row') is not None:
        identity += tuple('' if observation.get(key) is None else str(observation[key])
                          for key in ('workbook_url', 'sheet', 'row'))
    return identity


def publication_identity(observation):
    """Identify official content independently of the account's query or collection job."""
    if not isinstance(observation, dict) or not isinstance(observation.get('url'), str):
        raise ValueError('Invalid publication identity')
    identity = (observation['url'],)
    if (observation.get('workbook_url') == observation['url']
            and observation.get('sheet') is not None and observation.get('row') is not None):
        identity += (str(observation['sheet']), str(observation['row']))
    return identity


def automatic_id(source, observation):
    """Use publication identity across accounts, queries, retries and document versions."""
    if not isinstance(source, str):
        raise ValueError('Invalid collection source')
    key = json.dumps(publication_identity(observation), ensure_ascii=False, separators=(',', ':'))
    return 'auto-' + hashlib.sha256(key.encode()).hexdigest()[:24]


def automatic_opportunity(source, observation):
    """Build a deterministic catalog record from a completed evidence assessment."""
    assessment = observation.get('assessment')
    if not assessment or not assessment['auto_publish']:
        return None
    details = assessment.get('details')
    institution = observation.get('institution')
    issuer = details.get('issuer') if details else None
    if issuer and (not institution or normalized(institution) not in normalized(issuer['name'])):
        institution = issuer['name']
    # A later diary act can lead to the opening notice; its phase is not the contest's name.
    title = (f"{institution} — Edital {details['notice_id']}"
             if details and details.get('notice_id') and institution else observation['title'])
    return Opportunity(automatic_id(source, observation), title,
                       institution or observation['title'],
                       **assessment['fields'], source_url=assessment['source_url'],
                       observation_id=observation['id'], verification='automatic_evidence',
                       evidence=assessment['evidence'], details=assessment.get('details'), lifecycle=assessment.get('lifecycle'))
