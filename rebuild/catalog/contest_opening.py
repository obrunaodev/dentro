"""Recognize the bounded opening declaration printed on a qualified gazette page."""

from datetime import date
from itertools import groupby
import re

from rebuild.institutions.source import canonical, digest
from .act_identity_policy import _heading, _printed_line, _REGISTRY_ACRONYM


_TITLE = re.compile(
    r'(?P<ordinal>[1-9][0-9]{0,2}[º°]) CONCURSO PÚBLICO PARA A FORMAÇÃO DE CADASTRO DE RESERVA'
    r' EM CARGOS DE (?P<roles>[^,.:;]{1,120})', re.I)
_CONFLICTING_PREAMBLE = re.compile(r'\b(?:edital|torna públic[ao]|homologação)\b', re.I)
_FEDERAL_COURT = 'Tribunal Regional Federal '


def _declaration(issuer, text, title):
    preamble = re.escape(f'O PRESIDENTE DO {issuer}, tendo em vista ')
    opening = 'torna pública a realização de concurso público para a formação de cadastro de reserva nos cargos de '
    match = re.fullmatch(
        rf'{preamble}(?P<basis>.{{1,900}}), (?:e, )?{opening}(?P<roles>[^,.:;]{{1,120}}) '
        r'(?P<staff>dos quadros de pessoal (?:da|do|das|dos|de) [^,.:;]{1,140}), '
        r'mediante as condições estabelecidas neste edital\.', text, re.I)
    if (match is None or _CONFLICTING_PREAMBLE.search(match['basis'])
            or match['roles'].casefold() != title['roles'].casefold()):
        return None
    return {'ordinal':title['ordinal'],'roles':match['roles'],'staff_scope':match['staff']}


def derive_opening(qualification_id, policy, scope):
    """Prove an exact opening number, date, issuing institution and contest subject from reviewed words."""
    reader, institution = policy['reader'], policy['institution']
    issuer, source = reader['issuing_authority'], scope['proof']['source']
    fragments = scope['fragments']
    if (reader['page_digest'] != source['document_digest']
            or _REGISTRY_ACRONYM.sub('',institution['name']).casefold() != issuer.casefold()
            or len(fragments) != 1 or fragments[0]['part'] != 0):
        return None
    # A single contiguous declaration prevents selected ranges from skipping a conflicting reference.
    fragment = fragments[0]
    groups = [(top,list(words)) for top,words in groupby(fragment['words'],lambda word:round(word['bbox'][1]))]
    tops = [top for top,_ in groups]
    if (len(groups) < 3 or tops != sorted(set(tops))
            or any(not _printed_line([(fragment['page'],word) for word in line]) for _,line in groups)):
        return None
    lines = [tuple(word['text'] for word in line) for _,line in groups]
    heading = _heading(reader,lines[0])
    title = _TITLE.fullmatch(' '.join(lines[1]))
    if heading is None or heading[0] != lines[0] or title is None:
        return None
    number = heading[1]
    serial,_,year = number.partition('/')
    caption = f'EDITAL Nº {number} - TRF {issuer[len(_FEDERAL_COURT):]}'
    if (not issuer.casefold().startswith(_FEDERAL_COURT.casefold())
            or reader['act_identifier'].casefold() != caption.casefold()
            or int(serial) == 0 or (year and year != reader['act_date'][:4])):
        return None
    subject = _declaration(issuer,' '.join(word for line in lines[2:] for word in line),title)
    if subject is None:
        return None
    publication = {field:reader[field] for field in ('publication_date','gazette_name','section','page','source_url')}
    return {'version':1,'evidence_scope':'opening_declaration','scope_id':scope['scope_id'],
            'qualification_id':qualification_id,'source':source,'publication':publication,
            'issuer':{'kind':'institution','institution_id':institution['institution_id'],'name':issuer},
            'opening':{'identifier':reader['act_identifier'],'number':number,'act_date':reader['act_date']},
            'subject':subject,'declaration_sha256':digest(canonical(lines))}


def opening_key(observation):
    """Identify the legacy issuer and serial family shared by all its signed editions."""
    serial = observation['opening']['number'].partition('/')[0]
    return digest(canonical([observation['issuer']['institution_id'],int(serial)]))


def opening_edition(observation):
    """Identify the issuer, serial, and year printed in the original signed heading."""
    opening = observation['opening']
    serial,_,suffix = opening['number'].partition('/')
    signed = date.fromisoformat(opening['act_date'])
    if signed.isoformat()!=opening['act_date'] or (suffix and suffix!=f'{signed.year:04d}'):
        raise ValueError('Opening edition requires an exact signed calendar year')
    return observation['issuer']['institution_id'],int(serial),signed.year


def opening_edition_key(observation):
    """Give each signed edition an anchor key independent of its printed publication date."""
    return digest(canonical(opening_edition(observation)))
