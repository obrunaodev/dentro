"""Extract explicitly scoped vacancy quantities from an authorization statement."""
import hashlib
import re

from collectors.banks import normalized
from .ingestion_authorization_reference import authorization_order_reference

CLAIM_POLICY = 2


def authorization_quantity(text, reference):
    """Return one cited quantity only when the passage identifies the same order and role."""
    if not isinstance(text, str) or len(text) > 100000 or not isinstance(reference, str):
        raise ValueError('Invalid bounded authorization statement')
    matches = []
    for paragraph in text.splitlines():
        if len(paragraph) > 6000:
            continue
        clean = ' '.join(normalized(paragraph).split())
        if (not re.search(r'\bconcursos?\b', clean) or not re.search(r'\bautorizad[oa]s?\b', clean)
                or re.search(r'\b(?:nao|podera|poderao|hipotese|eventual|solicitad[oa]s?|previst[oa]s?)\b', clean)
                or authorization_order_reference(clean) != reference):
            continue
        quantity = list(re.finditer(r'\bsao\s+(\d{1,6})\s+vagas?\s+para\s+o\s+cargo\s+de\s+([^,;.]{5,160})', clean))
        if len(quantity) != 1:
            continue
        count, role = int(quantity[0][1]), quantity[0][2].strip()
        tail = clean[quantity[0].end():]
        if (count < 1 or re.search(r'\b(?:ou|e cargos?|outras? vagas?)\b', role)
                or re.match(r'\s*[,;]\s*(?:especialidade|area(?: de atuacao)?|enfase|perfil)\b', tail)):
            continue
        matches.append({'reference': reference, 'total': count, 'role': role,
                        'passage': paragraph.strip(), 'passage_sha256': hashlib.sha256(paragraph.strip().encode()).hexdigest()})
    return matches[0] if len(matches) == 1 else None


def authorization_quantities(text):
    """Find bounded, independently cited quantities in an institution's official page."""
    if not isinstance(text, str) or len(text) > 100000:
        raise ValueError('Invalid bounded authorization page')
    result = []
    for paragraph in text.splitlines():
        if len(paragraph) > 6000:
            continue
        reference = authorization_order_reference(normalized(paragraph))
        if reference is None:
            continue
        quantity = authorization_quantity(paragraph, reference)
        if quantity is not None:
            result.append(quantity)
            if len(result) > 32:
                return []
    return result
