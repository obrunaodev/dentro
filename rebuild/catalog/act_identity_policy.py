"""Recognize a narrow exact act identity from current source authority and reviewed words."""

from datetime import date
from itertools import groupby
import re

from rebuild.institutions.source import canonical, digest
from .identity import MONTHS


_NUMBER = re.compile(r'^edital n[º°.] ([0-9]{1,9}(?:/[0-9]{4})?)(?:\s|$)', re.I)
_ORDINAL = re.compile(r'[1-9][0-9]{0,2}[º°]')
_SUBJECT = re.compile(r'(dos quadros de pessoal (?:da|do|das|dos|de) [^.;:]{1,160}) fica devidamente homologado\b', re.I)
_REGISTRY_ACRONYM = re.compile(r' \([A-Z][A-Z0-9-]{1,15}\)$')


def _heading(reader, words):
    assertion = tuple(reader['required_text'][0].split())
    actual = words[:len(assertion)]
    if tuple(word.casefold() for word in actual) != tuple(word.casefold() for word in assertion):
        return None
    identifier = reader['act_identifier']
    stamp = date.fromisoformat(reader['act_date'])
    written_date = ('de', str(stamp.day), 'de', MONTHS[stamp.month-1], 'de', str(stamp.year))
    if (len(actual) < 9 or tuple(word.casefold() for word in actual[-6:]) != written_date
            or ' '.join(actual[:-6]).rstrip(',').casefold() != identifier.casefold()):
        return None
    number = _NUMBER.match(identifier)
    return (actual, number[1]) if number is not None else None


def _homologation(reader, body):
    if (len(body) < 4 or _ORDINAL.fullmatch(body[0]) is None
            or tuple(word.casefold() for word in body[1:3]) != ('concurso','público')):
        return None
    issuer = re.escape(reader['issuing_authority'])
    prefix = re.compile(rf'\bO PRESIDENTE DO {issuer} torna público que o resultado final no concurso público\b', re.I)
    literal = ' '.join(body)
    issuances = list(prefix.finditer(literal))
    if len(issuances) != 1:
        return None
    sentence = literal[issuances[0].end():].split('.',1)[0]
    subjects = list(_SUBJECT.finditer(sentence))
    if len(subjects) != 1:
        return None
    return subjects[0][1], ' '.join(body[:3])


def derive_observation(qualification_id, policy, scope):
    """Derive exact homologation metadata and full scoped literal digest from sealed native ranges."""
    reader, institution = policy['reader'], policy['institution']
    source = scope['proof']['source']
    registry_name = _REGISTRY_ACRONYM.sub('',institution['name'])
    if (reader['page_digest'] != source['document_digest']
            or registry_name.casefold() != reader['issuing_authority'].casefold()):
        return None
    parts = [(part, tuple(word['text'] for item in fragments for word in item['words']))
             for part, fragments in groupby(scope['fragments'], key=lambda item:item['part'])]
    body = parts[0][1]
    heading = _heading(reader, body)
    if heading is None:
        return None
    title, number = heading
    facts = _homologation(reader, body[len(title):])
    if facts is None:
        return None
    subject, edition = facts
    issuer = institution['institution_id']
    identity = {'issuer_id':issuer,'issuer':reader['issuing_authority'],'kind':'homologation','number':number,
                'act_identifier':reader['act_identifier'],'act_date':reader['act_date'],'heading':list(title),
                'subject':subject,'subject_id':'scope:'+digest(canonical([issuer,subject])),
                'edition_reference':{'kind':'scoped_ordinal','literal':edition}}
    publication = {field:reader[field] for field in ('publication_date','publication_assertion','gazette_name','section','page','source_url')}
    return {'version':1,'scope_id':scope['scope_id'],'qualification_id':qualification_id,'source':source,
            'identity':identity,'publication':publication,'literal_sha256':digest(canonical(parts))}


def authority_key(observation):
    """Find potentially conflicting observations by verified issuer, act kind and number."""
    identity = observation['identity']
    return digest(canonical([identity['issuer_id'],identity['kind'],identity['number']]))


def exact_identity(left, right):
    """Require exact sourced act metadata and all reviewed literal words, including annex boundaries."""
    return (left['identity'],left['literal_sha256']) == (right['identity'],right['literal_sha256'])
