"""Resolve explicitly named role scopes against current owned role-title evidence."""
import re

from collectors.banks import normalized


def resolve_role_scopes(events, roles):
    """Resolve a single exact role reference; keep unknown or mixed restrictions unresolved."""
    if (not isinstance(events, list) or len(events) > 10000 or not isinstance(roles, list) or len(roles) > 10000
            or any(not isinstance(role, dict) or not isinstance(role.get('id'), str)
                   or not isinstance(role.get('title'), str) or not 0 < len(role['title']) <= 2000
                   or not isinstance(role.get('evidence'), list) or not role['evidence'] for role in roles)):
        raise ValueError('Invalid role scope resolution input')
    result = []
    for event in events:
        if not isinstance(event, dict) or not isinstance(event.get('evidence'), list):
            raise ValueError('Invalid scoped event evidence')
        matches = []
        if event.get('scope') == 'unresolved' and event['evidence']:
            matches = [role for role in roles if all(_names_only_role(proof, role['title']) for proof in event['evidence'])]
        if event.get('scope') == 'unresolved' and event['evidence'] and len(event['evidence']) == 1:
            from .ingestion_coded_roles import coded_roles
            coded = coded_roles(event['evidence'][0]['passage'], roles)
            if coded:
                proofs = [proof for role in coded for proof in role['evidence']]
                result.append({**event, 'scope': 'roles', 'subjects': [role['id'] for role in coded], 'scope_evidence': proofs})
                continue
        if len(matches) == 1:
            role = matches[0]
            result.append({**event, 'scope': 'roles', 'subjects': [role['id']], 'scope_evidence': role['evidence']})
        else:
            result.append(event)
    return result


def _names_only_role(proof, title):
    if not isinstance(proof, dict) or not isinstance(proof.get('passage'), str):
        raise ValueError('Invalid role reference passage')
    text = ' '.join(normalized(proof['passage']).split())
    if len(re.findall(r'\bcargos?\b', text)) != 1 or re.search(
            r'\b(?:bloco|blocos|campus|unidade|unidades|municipio|municipios|localidade|localidades|regiao|regioes|polo|polos)\b', text):
        return False
    # A known title inside a list or a location restriction cannot prove the entire affected scope.
    pattern = r'\b(?:para|referente|relativo)\s+(?:o|ao)\s+cargo\s+(?:de\s+)?' + re.escape(normalized(title)) + r'\s*[.;]?\s*$'
    match = re.search(pattern, text)
    if match is None:
        return False
    return re.search(r'\b(?:e|ou|tambem|exceto|salvo|para|referente|relativo)\b', text[:match.start()]) is None
