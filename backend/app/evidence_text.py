"""Read eligibility evidence from complete official documents with page references."""
import re
import unicodedata
from reference_data import role_family_pattern


def document_passages(document):
    """Read overlapping text blocks without the collector's display-snippet limit."""
    if not isinstance(document, dict) or not isinstance(document.get('url'), str):
        raise ValueError('Invalid official document')
    pages = document.get('pages', [])
    if not isinstance(pages, list):
        raise ValueError('Invalid official document pages')
    passages = []
    for page in pages:
        if not isinstance(page, dict) or not isinstance(page.get('text'), str):
            raise ValueError('Invalid official page text')
        lines = page['text'].splitlines()
        for index in range(0, len(lines), 8):
            text = '\n'.join(lines[max(0, index - 3):index + 14]).strip()
            if text:
                passages.append({'passage': text, 'source_url': document['url'], 'page': page['page']})
    return passages


def governing_regime(passages, normalize):
    """Recognize an explicitly governing statute without treating a syllabus citation as a regime."""
    evidence = []
    for passage in passages:
        text = normalize(passage['passage'])
        governing = re.search(r'\b(?:regid[oa]s?|regime juridico|relacao de trabalho|nos termos|subordinad[oa]s?)\b', text)
        if governing and re.search(r'\bestatuto (?:d[ao]s? )?servidores(?: publicos)?\b', text):
            evidence.append(passage)
        elif re.search(r'\b(?:regime juridico (?:unico )?(?:dos|de) servidores publicos|regime estatutario|servidores? estatutarios?)\b', text):
            evidence.append(passage)
        elif re.search(r'\bregime juridico aplicado aos servidores\b.{0,100}\be o estatutario\b', text):
            evidence.append(passage)
    return evidence


def employment_passages(document, passages, normalize):
    """Separate the employment framework from labor-law references in exam syllabi."""
    selected = []
    for passage in passages:
        text = normalize(passage['passage'])
        if re.search(r'\b(?:ex[- ]servidor|condicao de desempregado|isencao da taxa|doador|'
                     r'comprovacao de experiencia profissional|trabalho desempenhado em regime)\b', text):
            continue
        binding = re.search(r'\b(?:regime (?:juridico|celetista|estatutario|da clt)|relacao de trabalho|'
                            r'regime (?:da|de|do) (?:consolidacao|clt|contratacao)|sob o regime|'
                            r'regid[oa]s? pela|subordinad[oa]s? ao|nos termos (?:d[ao]s? )?(?:lei|decreto))\b', text)
        if binding:
            selected.append(passage)
    return selected


def role_is_job(passage, pattern, normalize):
    """Reject IT qualifications offered for a different job and references in a syllabus."""
    text = normalize(passage['passage'])
    for match in re.finditer(pattern, text):
        before = text[:match.start()]
        barriers = list(re.finditer(r'\b(?:requisitos?|qualificacao|formacao|escolaridade|diploma|graduacao|bibliografia|'
                                   r'conteudo programatico|conhecimentos basicos|conhecimentos gerais|atribuicoes)\b', before))
        boundaries = [entry for entry in re.finditer(r'\b(?:cargo|emprego publico)\s+requisitos?\s+(?:ac\s+pcd\s+ppp\s+)?(?:jornada\s+)?(?:local da vaga\s+)?(?:remuneracao\s+)?|'
                      r'\b(?:cargo|emprego|especialidade|funcao)\s*[:–-]|\b\d{2,4}\s+(?=' + role_family_pattern(normalize) + ')', text)
                      if entry.end() <= match.start()]
        if barriers and (not boundaries or barriers[-1].start() > boundaries[-1].end()):
            continue
        if 'tecnico e tecnologico' in match.group() or 'magisterio' in match.group():
            continue
        return True
    return False


def vacancy_context(passage, normalize):
    """Require a vacancy, qualification, or job-table context for a literal IT role."""
    text = normalize(passage['passage'])
    return bool(re.search(r'\b(?:cargos?|empregos?|especialidades?|funcao|vagas?|cadastro de reserva|'
                          r'qualificacao exigida|requisitos?|codigos?)\b', text))


def workplace_locations(passages, states=(), municipality_index=None):
    """Read locations inside placement clauses, excluding unrelated UF abbreviations in tables."""
    locations = []
    for passage in passages:
        for match in re.finditer(r'\b(?:lota[çc][aã]o|loca(?:l|is) de (?:trabalho|exerc[ií]cio)|vagas? (?:para|em))\b[^.;\r\n]{0,240}', passage['passage'], re.I):
            literal = match.group()
            clause = ''.join(char for char in unicodedata.normalize('NFKD', literal)
                             if not unicodedata.combining(char))
            for state in states:
                code, literal_name = state['code'], state['name']
                name = ''.join(char for char in unicodedata.normalize('NFKD', literal_name)
                               if not unicodedata.combining(char))
                # A folded single-word proper name may collide with ordinary Portuguese words.
                named = (re.search(r'\b' + re.escape(literal_name) + r'\b', literal, re.I)
                         or re.search(r'\bestado (?:de|do|da)\s+' + re.escape(name) + r'\b', clause, re.I))
                abbreviation = re.search(r'(?:\b(?:lotacao|loca(?:l|is) de (?:trabalho|exercicio))\s*[:–-]?\s*|/|\bestado (?:de|do)\s+)'
                                         + '(?-i:' + re.escape(code) + r')\b', clause, re.I)
                if named or abbreviation:
                    locations.append(code)
            value = re.sub(r'^[^:–-]+[:–-]\s*', '', clause).strip().casefold()
            if municipality_index is not None:
                cities = [value] if value in municipality_index else re.split(r'\s*,\s*|\s+e\s+', value)
                for city in cities:
                    matches = municipality_index.get(city, ())
                    if len(matches) == 1:
                        locations.extend(matches)
    return list(dict.fromkeys(locations))


def governing_workplace(document, normalize, states=()):
    """Identify an express geographic scope applying to the institution's entire vacancy pool."""
    references, locations = [], set()
    for page in document.get('pages', [])[:3]:
        text = normalize(page['text'])
        if not re.search(r'\b(?:quadro (?:permanente )?de pessoal|provimento de cargos)\b', text):
            continue
        for state in states:
            code, name = state['code'], state['name']
            if re.search(r'\bjurisdicao (?:no|abrangendo o) estado (?:de|do|da) ' + re.escape(normalize(name)) + r'\b', text):
                locations.add(code)
                references.append({'passage': page['text'][:3500], 'source_url': document['url'], 'page': page['page']})
    return (next(iter(locations)), references) if len(locations) == 1 else (None, [])


def opening_document(document, normalize):
    """Separate an opening notice from later results that also call themselves editais."""
    pages = document.get('pages', [])
    if not pages:
        return document.get('kind') in ('edital', 'notice')
    header = ' '.join(normalize('\n'.join(page['text'] for page in pages[:2])).split())[:7000]
    portaria = re.search(r'\bportaria\b', header[:400])
    edital = re.search(r'\bedital\b', header[:400])
    if portaria and (edital is None or portaria.start() < edital.start()) and re.search(
            r'\b(?:autoriza|autorizada|autorizado)\b.{0,160}\bconcurso publico\b', header[:1800]):
        # Authorizations set a future edital deadline; that obligation is not an opening notice.
        return False
    if re.search(r'\bedital\b.{0,100}\b(?:de convocacao|de homologacao|de resultado)\b', header[:600]):
        return False
    if re.search(r'\b(?:torna public[oa]s? os seguintes resultados|resultado (?:final|preliminar) na|convoca os candidatos)\b', header[:1800]):
        return False
    if re.search(r'\bedital\b.{0,100}\babertura (?:de inscricoes|do concurso)\b', header):
        return True
    if re.search(r'\bestabelece as normas para a realizacao de concurso publico\b', header[:1800]):
        return True
    if re.search(r'\b(?:torna pu\s*blic[oa]|faz saber)\b.{0,400}\b(?:realiza\s*cao (?:de|do) (?:um )?concurso publico|'
                 r'sera realizado.{0,100}concurso publico|estarao abertas.{0,150}inscricoes|'
                 r'abertura.{0,100}concurso publico|concurso publico para (?:o )?provimento)\b', header):
        return True
    return False
