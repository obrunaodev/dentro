"""Extract literal passages using document vocabulary and user-selected role terms."""
import re

def candidate_evidence(pages, role_terms=None):
    """Return literal passages for human review without inferring eligibility."""
    expressions = {
        'selection': r'\bconcurso p[úu]blico\b|\bprocesso seletivo simplificado\b',
        'regime': r'\b(?:estatut[aá]rio|celetista|consolida[cç][aã]o das leis do trabalho|CLT|Lei\s*(?:n[ºo°.]?\s*)?[0-9.,]+)\b',
        'workplace': r'\b(?:lota[cç][aã]o|loca(?:l|is) de (?:trabalho|exerc[ií]cio)|exerc[ií]cio|vagas?)\b.{0,160}\b[A-ZÀ-Ý][A-Za-zÀ-ÿ ]*(?:/[A-Z]{2})?\b',
        'amendment': r'\b(?:retifica[cç][aã]o|retifica|altera[cç][aã]o de cronograma)\b',
        'authorization': r'\b(?:autoriza[cç][aã]o|autorizad[oa])\b',
        'dates': r'\b(?:inscri[cç][aã]o|inscri[cç][oõ]es|prova)\b.{0,400}\b(?:\d{1,2}/\d{1,2}/\d{4}|\d{1,2}\s+de\s+(?:janeiro|fevereiro|mar[cç]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)\s+de\s+\d{4})\b',
    }
    if role_terms is not None:
        if not isinstance(role_terms,list) or any(not isinstance(term,str) or not term for term in role_terms):
            raise ValueError('Invalid research role terms')
        if role_terms:
            expressions['role'] = r'(?<!\w)(?:' + '|'.join(re.escape(term).replace(r'\ ', r'\s+') for term in role_terms) + r')(?!\w)'
    evidence = []
    counts = {kind: 0 for kind in expressions}
    seen = set()
    for page in pages:
        lines = [' '.join(line.split()) for line in page['text'].splitlines()]
        for index, line in enumerate(lines):
            if not line:
                continue
            for kind, pattern in expressions.items():
                if counts[kind] >= 15:
                    continue
                contextual = kind in ('role', 'workplace', 'regime', 'dates')
                passage = '\n'.join(lines[max(0, index - 2):index + 1]) if contextual else line
                match = re.search(pattern, passage, re.I | re.S)
                identity = (kind, page['page'], match.group() if match and contextual else index)
                if match and identity not in seen:
                    start = max(0, match.start() - 200)
                    evidence.append({'kind': kind, 'page': page['page'], 'passage': passage[start:start + 500]})
                    seen.add(identity)
                    counts[kind] += 1
    return evidence

