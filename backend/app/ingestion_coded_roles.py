"""Resolve complete explicitly coded role lists against owned opening facts."""
import re

from collectors.banks import normalized


def coded_roles(passage, roles):
    """Return matching roles only when every cited code has one named role."""
    text = ' '.join(normalized(passage).split())
    if re.search(r'\b(?:blocos?|campus|unidades?|municipios?|localidades?|regioes|polos?|exceto|salvo|ressalvad[oa]s?|excluindo)\b', text):
        return []
    # Gazette headings can repeat the final code before the operative paragraph.
    # Use the completed act's own list; headings do not define its scope.
    operative = re.search(r'\bhomologou\s+(?:os?\s+)?resultados?\s+fina(?:l|is)\b', text)
    if operative is not None:
        text = text[operative.start():]
    refs = list(re.finditer(r'\bcod(?:igo)?\.?\s*(\d{2,6})\b', text))
    if not refs or len(refs) > 200:
        return []
    resolved = []
    for index, ref in enumerate(refs):
        start = refs[index - 1].end() if index else max(0, ref.start() - 250)
        prefix = text[max(start, ref.start() - 250):ref.start()]
        candidates = []
        code_owners = [role for role in roles if isinstance(role, dict) and isinstance(role.get('title'), str)
                       and re.search(r'\b' + re.escape(ref[1]) + r'\s*$', role['title'])]
        if len(code_owners) != 1:
            return []
        for role in code_owners:
            title = role.get('title') if isinstance(role, dict) else None
            if not isinstance(title, str):
                continue
            code = re.search(r'\b(\d{2,6})\s*$', title)
            if code is None or code[1] != ref[1]:
                continue
            base = re.split(r'\s*/\s*|\s+[–—-]\s+', title, maxsplit=1)[0]
            base = re.sub(r'\s+\d{2,6}\s*$', '', base)
            if len(base) >= 6 and re.search(r'\b' + re.escape(normalized(base)) + r'\b', prefix):
                candidates.append(role)
        if len(candidates) != 1:
            return []
        resolved.append(candidates[0])
    return list({role['id']: role for role in resolved}.values())
