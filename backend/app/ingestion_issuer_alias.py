"""Verify institution name variants explicitly connected within one official act."""
import re

from collectors.banks import normalized
from .ingestion_employers import issuer_name_key


def same_act_issuer_alias(text, legal_name, displayed_name):
    """Require a full issuer, a distinct multiword alias and the same explicit acronym."""
    if any(not isinstance(value, str) or not value.strip() for value in (text, legal_name, displayed_name)):
        raise ValueError('Invalid issuer alias evidence')
    if len(text) > 1_000_000 or any(len(value) > 500 for value in (legal_name, displayed_name)):
        raise ValueError('Issuer alias evidence exceeds its bound')
    legal, alias = issuer_name_key(legal_name), issuer_name_key(displayed_name)
    if legal == alias or len(alias.split()) < 3 or len(legal.split()) < 3:
        return None
    folded = normalized(text)
    legal_pattern, alias_pattern = _name_pattern(legal), _name_pattern(alias)
    # The legal issuer must appear in the act's opening, not only in a citation.
    if re.search(legal_pattern, folded[:8000]) is None:
        return None
    definitions = _abbreviations(folded, legal_pattern)
    aliases = _abbreviations(folded, alias_pattern)
    shared = set(definitions) & set(aliases)
    if len(shared) != 1:
        return None
    acronym = next(iter(shared))
    if _conflicting_definitions(folded, legal, alias, acronym):
        return None
    return {'legal_name': legal_name, 'displayed_name': displayed_name, 'acronym': acronym.upper(),
            'legal_passage': definitions[acronym], 'alias_passage': aliases[acronym]}


def act_issuer_aliases(text, legal_name):
    """Discover only name variants explicitly tied to the full issuer's acronym in the act."""
    if not isinstance(text, str) or not isinstance(legal_name, str) or not text.strip() or not legal_name.strip():
        raise ValueError('Invalid issuer alias search')
    if len(text) > 1_000_000 or len(legal_name) > 500:
        raise ValueError('Issuer alias search exceeds its bound')
    folded, key = normalized(text), issuer_name_key(legal_name)
    definitions = _abbreviations(folded, _name_pattern(key))
    if len(definitions) != 1:
        return []
    acronym = next(iter(definitions))
    first = re.findall(r'[a-z0-9]+', key)
    if not first:
        return []
    pattern = r'(?<![a-z0-9])(' + re.escape(first[0]) + r'(?:[ \t]+[a-z0-9]+){2,20})[ \t]*[-–—][ \t]*' + re.escape(acronym) + r'\b'
    candidates = {' '.join(match.group(1).split()) for match in re.finditer(pattern, folded)}
    proofs = [proof for candidate in sorted(candidates) if (proof := same_act_issuer_alias(text, legal_name, candidate))]
    return proofs if len(proofs) <= 16 else []


def _name_pattern(name):
    tokens = re.findall(r'[a-z0-9]+', name)
    return r'(?<![a-z0-9])' + r'[\s,.]+'.join(map(re.escape, tokens)) + r'(?![a-z0-9])'


def _abbreviations(text, name):
    pattern = name + r'\s*(?:\(\s*([a-z]{3,12})\s*\)|[-–—]\s*([a-z]{3,12})\b)'
    matches = {}
    for match in re.finditer(pattern, text):
        acronym = match.group(1) or match.group(2)
        matches[acronym] = match.group(0)[:500]
    return matches


def _conflicting_definitions(text, legal, alias, acronym):
    first = {name.split()[0] for name in (legal, alias)}
    starts = '|'.join(map(re.escape, sorted(first)))
    pattern = (r'(?<![a-z0-9])((?:' + starts + r')(?:[ \t,]+[a-z0-9]+){2,20})'
               r'\s*(?:\(\s*' + re.escape(acronym) + r'\s*\)|[-–—]\s*' + re.escape(acronym) + r'\b)')
    names = {issuer_name_key(match.group(1)) for match in re.finditer(pattern, text)}
    return bool(names - {legal, alias})
