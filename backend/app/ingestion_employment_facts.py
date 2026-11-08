"""Retain explicit opening-notice employment clauses without inferring a regime from an institution."""
import hashlib
import re

from collectors.banks import normalized, public_url
from .evidence_text import employment_passages, governing_regime, opening_document


def extract_employment_frameworks(document):
    """Propose cited whole-vacancy regimes from at most eight accepted physical pages."""
    if (not isinstance(document, dict) or not public_url(document.get('url'))
            or not isinstance(document.get('sha256'), str) or not re.fullmatch('[a-f0-9]{64}', document['sha256'])
            or not isinstance(document.get('pages'), list) or not 1 <= len(document['pages']) <= 8):
        raise ValueError('Invalid bounded employment document')
    proposals = []
    first = document.get('owned_first_page', 1)
    if type(first) is not int or first < 1:
        raise ValueError('Invalid opening-page ownership boundary')
    for page in document['pages']:
        if (not isinstance(page, dict) or type(page.get('page')) is not int or page['page'] < 1
                or not isinstance(page.get('text'), str) or len(page['text']) > 200000
                or page.get('validation', {}).get('accepted') is not True):
            raise ValueError('Employment clauses require accepted physical page text')
        if page['page'] != first or not opening_document({**document, 'pages': [page]}, normalized):
            continue
        # Inherit only an operative opening page. Later syllabi, examples and
        # documents describing a different employment framework cannot supply it.
        text = page['text']
        syllabus = re.search(r'(?im)^\s*(?:\d+(?:\.\d+)*[.)]?\s+)?(?:conte[uú]do program[aá]tico|programa de provas|bibliografia)\b', text)
        if syllabus is not None:
            text = text[:syllabus.start()]
        sections = re.split(r'\n\s*\n|(?m:^[ \t]*(?=\d+\.(?:\d+\.)?[ \t]+))|'
                            r'(?im:^[ \t]*(?=(?:cargo|emprego(?: p[uú]blico)?)[ \t]*[:–—-]))', text)
        for section in sections:
            if not section.strip() or len(section) > 4000 or not _whole_vacancy_clause(section):
                continue
            citation = {'source_url': document['url'], 'sha256': document['sha256'], 'page': page['page'],
                'passage': section.strip(), 'text_sha256': hashlib.sha256(page['text'].encode()).hexdigest(),
                'scope': 'all_document_vacancies', 'unit_key': document.get('unit_key', 'whole')}
            framework = employment_passages(document, [citation], normalized)
            statutory_order = re.search(r'\b(?:considerando o disposto|nos termos)\s+(?:n[ao]s?|d[ao]s?)\s+leis?\s*'
                r'(?:n[.oº°]*\s*)?8[.]?112\b', normalized(section)) is not None
            statutory = statutory_order or bool(governing_regime(framework, normalized)) or bool(framework) and re.search(
                r'\bregime juridico (?:unico )?estatutario\b', normalized(section)) is not None
            clt = bool(framework) and re.search(r'\b(?:regime (?:celetista|(?:da )?clt)|'
                r'(?:regime (?:da )?|regid[oa]s? pela )consolidacao das leis do trabalho|regid[oa]s? pela clt)\b', normalized(section)) is not None
            for regime, present in (('statutory', statutory), ('clt', clt)):
                if present:
                    proposals.append({'regime': regime, 'scope': 'all_document_vacancies', 'evidence': [citation]})
    return proposals


def _whole_vacancy_clause(section):
    text = ' '.join(normalized(section).split())
    if re.search(r'\b(?:conteudo programatico|programa de provas|bibliografia|conhecimentos (?:basicos|especificos)|'
                 r'questao|exemplo|poderao?|poderiam?|podem|caso|nao|exceto|apenas|somente|exclusivamente|para o cargo|cargo de|emprego de|especialidade de|bloco\s+\w+)\b', text):
        return False
    whole = re.search(r'\b(?:todos os (?:cargos|empregos)|os candidatos (?:aprovados|admitidos)|'
                      r'os empregados (?:admitidos|contratados)|os servidores (?:admitidos|nomeados))\b', text)
    opening = re.search(r'\bconcurso publico\b.{0,600}\b(?:admissao de candidatos|provimento (?:de|dos) cargos|'
                        r'preenchimento de vagas|quadro de empregos)\b', text)
    return whole is not None or opening is not None


def apply_document_frameworks(roles, facts):
    """Inherit only an opening document's own cited regime; conflicting legal text stays unknown."""
    if (not isinstance(roles, list) or not isinstance(facts, list) or len(roles) > 10000 or len(facts) > 10000
            or any(not isinstance(item, dict) for item in roles + facts)):
        raise ValueError('Invalid employment reconciliation input')
    # Older fact packets have no framework fields. They cannot confer employment
    # context; the versioned fact-refresh worker supplies the new packets.
    openings = {(fact['digest'], fact.get('unit_key', 'whole')) for fact in facts if fact.get('opening_notice') is True}
    frameworks, local, conflicts = {}, {}, set()
    for fact in facts:
        for role in fact.get('roles', []):
            if role['regime'] is not None:
                local.setdefault(role['id'], set()).add(role['regime'])
            if role.get('regime_conflict') is True:
                conflicts.add(role['id'])
        key = (fact['digest'], fact.get('unit_key', 'whole'))
        if key in openings:
            frameworks.setdefault(key, []).extend(fact.get('employment_frameworks', []))
    result = []
    for original in roles:
        role = {**original, 'evidence': {field: list(proofs) for field, proofs in original['evidence'].items()}}
        keys = {(proof['sha256'], proof.get('unit_key', 'whole')) for proof in role['evidence']['title']}
        governing = [framework for key in keys for framework in frameworks.get(key, [])]
        known = {framework['regime'] for framework in governing} | local.get(role['id'], set())
        if role['regime'] is not None:
            known.add(role['regime'])
        if governing or role['id'] in conflicts:
            role['regime'] = next(iter(known)) if len(known) == 1 and role['id'] not in conflicts else None
            if len(known) > 1 or role['id'] in conflicts:
                role['regime_conflict'] = True
            role['evidence']['regime'].extend(proof for framework in governing for proof in framework['evidence'])
        result.append(role)
    return result
