"""Derive a contest opening from a current issuer attachment and gazette extract."""

from datetime import date
from itertools import groupby
import re

from rebuild.core.encoding import canonical, digest
from rebuild.catalog.act_identity_policy import _printed_line
from rebuild.catalog.identity import MONTHS


_NUMBER = r'N[º°.O] (?P<number>[0-9]{1,9}/[0-9]{4})'
_HEADING = re.compile(rf'EDITAL D[OE] CONCURSO PÚBLICO {_NUMBER}, '
                      r'(?P<day>[0-9]{1,2}) DE (?P<month>[^ ]+) DE (?P<year>[0-9]{4})',re.I)
_SECTION = re.compile(r'1\.? (?:DAS )?DISPOSIÇÕES PRELIMINARES',re.I)
_UNSAFE_BASIS = (r'nulidade|anulaç\w*|proposta|consulta pública|não|retifica\w*|homologa\w*|'
                 r'convoca\w*|cancela\w*|suspende\w*|revoga\w*')
_LEGAL_BASIS = (r'no uso (?:de )?suas atribuições(?: legais)?|considerando (?:seu|o) regulamento interno|'
                r'em conformidade com (?:os preceitos constitucionais|o art(?:igo|\.))[^;!?]{1,1000}?')
_OPENING = r'(?:torna pública a (?:abertura|realização)|estabelece as normas para a realização|abre inscrições para)'
_PUBLIC_JOBS = r'(?:preenchimento|provimento) de (?:vagas (?:do|no) )?quadro de empregos públicos'
_CLT = r'(?:sob o|pelo) regime (?:da consolidação das leis do trabalho\s*[-–—]\s*)?(?:da )?CLT'
_DECLARATION = (
    rf'(?:(?P<basis>{_LEGAL_BASIS}), )?{_OPENING} (?:de |do |o )?concurso público'
    rf'(?: destinado à (?:seleção|admissão) de candidatos)? para (?:o )?{_PUBLIC_JOBS}'
    rf'(?: da empresa| do órgão)?,? {_CLT}'
)
_ATTACHMENT_END = r'(?:,? (?:mediante as condições estabelecidas neste edital e em seus anexos|conforme as condições deste edital))?'
_NOTICE_END = r'(?: e demais normas estabelecidas em| conforme)?'


def _pattern(phrase, *, compact):
    # The gazette's retained text sometimes removes spaces inside official names.
    return phrase.replace(' ','') if compact else phrase


def _operative(body, end, *, compact=False):
    opening = re.fullmatch(_pattern(_DECLARATION+end,compact=compact),body,re.I)
    if opening is None:
        return False
    boundary = '' if compact else r'\b'
    conflict = _pattern(_UNSAFE_BASIS,compact=compact)
    return re.search(rf'{boundary}(?:{conflict}){boundary}',opening['basis'] or '',re.I) is None


def _lines(words):
    groups = [list(group) for _,group in groupby(words,lambda word:round(word['bbox'][1]))]
    tops = [group[0]['bbox'][1] for group in groups]
    if tops != sorted(set(tops)) or any(not _printed_line([(1,word) for word in group]) for group in groups):
        return []
    return [' '.join(word['text'] for word in group) for group in groups]


def _body(scope, window):
    fragments, pages = scope['fragments'],window['pages']
    if len(fragments)!=1 or len(pages)!=1:
        return None
    fragment,page = fragments[0],pages[0]
    keys = ('page','candidate_id','decision_id','decision_digest')
    if (page['state']!='native_evidence' or fragment['page']!=1 or fragment['part']!=0 or fragment['start']!=0
            or any(fragment[key]!=page[key] for key in keys)):
        return None
    words = page['words']
    stop = fragment['stop']
    if not 0<stop<=300 or stop>=len(words) or fragment['words']!=words[:stop]:
        return None
    prefix = words[:stop+12]
    if any(word['order']!=index for index,word in enumerate(prefix)):
        return None
    lines,following = _lines(words[:stop]),_lines(words[stop:stop+12])
    if (not lines or len(lines)<3 or not following or not _SECTION.fullmatch(following[0])
            or words[stop]['bbox'][1]-words[stop-1]['bbox'][1] <= 1):
        return None
    return lines


def _notice_number(notice, issuer, acronym):
    name = re.escape(''.join(issuer.split()))
    label = re.escape(acronym)
    extract = re.match(
        rf'EXTRATOD[OE]EDITALN[º°.O](?P<header>[0-9]{{1,9}}/[0-9]{{4}}),?CONCURSOPÚBLICOD[AOE]{label}\.'
        rf'[AO]{name}[-–—]{label},(?P<declaration>.{{1,1400}}?)'
        r'EDITALN[º°.O](?P<body>[0-9]{1,9}/[0-9]{4})\b', ''.join(notice.split()),re.I)
    if extract is None:
        return None
    header,body = (tuple(int(part) for part in extract[key].split('/')) for key in ('header','body'))
    return header if header==body and _operative(extract['declaration'],_NOTICE_END,compact=True) else None


def _identity(lines, printed_number, published):
    heading = _HEADING.fullmatch(lines[0])
    if heading is None or printed_number is None:
        return None
    number = heading['number']
    serial,year = (int(part) for part in number.split('/'))
    if serial==0 or (serial,year)!=printed_number:
        return None
    try:
        month = MONTHS.index(heading['month'].casefold())+1
        signed = date(int(heading['year']),month,int(heading['day']))
    except ValueError:
        return None
    if signed.year!=year or signed.isoformat()>published:
        return None
    return {'identifier':f'EDITAL Nº {number}','number':number,'act_date':signed.isoformat()}


def _subject(lines, issuer, acronym):
    name,label = re.escape(issuer),re.escape(acronym)
    statement = re.fullmatch(rf'[AO] {name} [-–—] {label}, (?P<body>.{{1,1600}})\.',
                             ' '.join(lines[1:]),re.I)
    if statement is None or not _operative(statement['body'],_ATTACHMENT_END):
        return None
    return {'scope':'quadro_de_empregos_publicos','regime_as_printed':'CLT'}


def derive_handoff_opening(scope, window, binding):
    """Return a source-qualified historical opening, or None for unsupported printed scope."""
    snapshot, policy = binding.snapshot,binding.policy
    qualification,source = snapshot.qualification,scope['proof']['source']
    handoff = qualification['evidence']['handoff']
    receipt = handoff['current_receipt']
    if (source!=window['source'] or window['native_policy_revision']!=scope['proof']['native_policy_revision']
            or (source['origin_id'],source['source_key'],source['receipt_binding'],source['document_digest'])
               !=(qualification['origin_id'],handoff['source_key'],handoff['receipt_binding'],receipt['document_digest'])
            or window['provenance']['current_receipt']!=receipt):
        return None
    lines = _body(scope,window)
    if lines is None:
        return None
    published = qualification['range_day']['publication_day']
    printed_number = _notice_number(snapshot.notice['text'],policy.legal_name,policy.notice_acronym)
    opening = _identity(lines,printed_number,published)
    subject = _subject(lines,policy.legal_name,policy.notice_acronym)
    if opening is None or subject is None:
        return None
    notice = qualification['evidence']['notice']
    return {'version':1,'evidence_scope':'opening_declaration','scope_id':scope['scope_id'],
            'qualification_id':qualification['qualification_id'],'issuer_binding_id':binding.identity,
            'source':source,'publication':{'publication_date':published,'source_url':notice['gazette_url'],
                                            'page':notice['printed_page'],'edition_id':notice['edition_id']},
            'issuer':{'kind':'institution','institution_id':policy.institution_id,'name':policy.legal_name},
            'opening':opening,'subject':subject,'declaration_sha256':digest(canonical(lines))}
