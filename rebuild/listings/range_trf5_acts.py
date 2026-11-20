"""Extract and bind narrowly scoped TRF5 staff competition acts."""
from datetime import date, datetime
import re

from rebuild.blind.handoff_html import normalized
from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.institutions.source import canonical, digest
from rebuild.listings.range_trf5_form import MONTHS, TRF5_DIARY_FORM


PROOF_TYPE = 'trf5-administrative-diary-v1'
ISSUER_ID = 'institution:' + digest(b'cnj\x00169373')
ISSUER_NAME = 'Tribunal Regional Federal da 5ª Região'
BENEFICIARY = {'institution_id': ISSUER_ID, 'name': ISSUER_NAME + ' (TRF5)',
               'level': 'federal', 'power': 'judiciary', 'jurisdiction_uf': None, 'jurisdiction_city': None}
NUMBER = r'[1-9][0-9]{0,5}'
DAY = r'\d{2}/\d{2}/20\d{2}'
LONG_DAY = r'(\d{1,2}) de ([a-z]+) de (20\d{2})'
SEI_SIGNATURE = re.compile(r'documento assinado eletronicamente por .{1,260}?, em (' + DAY + r'), as ')
OPENING = re.compile(r'\bedital\s+n[ºo.]\s*(' + NUMBER + r'), de ' + LONG_DAY)
WITHDRAWAL = re.compile(r'\bresultado final, homologado pelo ato n[ºo.]\s*(' + NUMBER + r'), de (' + DAY
                       + r'), publicado no diario oficial da uniao de (' + DAY + r'), secao 1\b')
OPENING_DOU = re.compile(r'\bedital de abertura de inscricoes do concurso publico publicado no '
                         r'diario oficial da uniao de (' + DAY + r'), secao 3\b')
HEADINGS = {
    'ato': re.compile(r'^\s*(ATO Nº (' + NUMBER + r')/(20\d{2}))\s*$'),
    'edital': re.compile(r'^\s*(EDITAL DE CONCURSO PÚBLICO PARA SERVIDORES Nº (' + NUMBER + r')/(20\d{2}))\s*$'),
    'decisao': re.compile(r'^\s*(PA Nº (\d{7}-\d\d[.]20\d{2}[.]4[.]05[.]\d{4}))\s*$'),
}


def printed_day(value):
    """Parse the source's day/month/year date without locale dependence."""
    return datetime.strptime(value, '%d/%m/%Y').date()


def long_day(day, month, year):
    """Parse a bounded, accent-folded Portuguese signing date."""
    return date(int(year), MONTHS.index(month) + 1, int(day))


def identity(kind, identifier, signed):
    """Return a typed identity in the official court's CNJ namespace."""
    return {'issuer_id': ISSUER_ID, 'kind': kind, 'identifier': identifier, 'signed_on': signed.isoformat()}


def _lead(kind, body):
    if kind == 'edital' and 'procedimento de heteroidentificacao' in body and 'situacao sub judice' in body:
        matches = OPENING.findall(body)
        if len(matches) == 1 and normalized(ISSUER_NAME) in body:
            number, *signed = matches[0]
            return {'progress': 'convocação para heteroidentificação sub judice', 'opening_number': number,
                    'opening_signed': long_day(*signed).isoformat()}
    if kind == 'ato' and 'pedido de desistencia de nomeacao' in body and 'concurso publico' in body:
        acts, openings = WITHDRAWAL.findall(body), OPENING_DOU.findall(body)
        if len(acts) == len(openings) == 1 and normalized(ISSUER_NAME) in body and ' - ibfc' in body:
            number, signed, published = acts[0]
            return {'progress': 'desistência de nomeação e reposicionamento', 'homologation_number': number,
                    'homologation_signed': printed_day(signed).isoformat(),
                    'homologation_published': printed_day(published).isoformat(),
                    'opening_published': printed_day(openings[0]).isoformat()}
    if kind == 'decisao' and 'nomeio ' in body and 'em virtude de habilitacao em concurso publico' in body:
        return {'progress': 'nomeação', 'reason': 'unresolved_exact_opening_reference'}
    if ((kind == 'edital' and 'concurso publico' in body) or
            (kind == 'ato' and 'pedido de desistencia de nomeacao' in body and 'concurso publico' in body)):
        return {'progress': 'ato de concurso público', 'reason': 'unresolved_exact_opening_reference'}
    return None


def _page_leads(page, number, available):
    lines = page.splitlines()
    for index, line in enumerate(lines):
        for kind, pattern in HEADINGS.items():
            match = pattern.fullmatch(line)
            if match is None:
                continue
            # Citation fragments in an act body cannot start a second act before its first signature.
            remaining = normalized(' '.join(lines[index + 1:]))
            signature = SEI_SIGNATURE.search(remaining)
            if signature is None:
                continue
            signed = printed_day(signature[1])
            if signed > available or (kind != 'decisao' and signed.year != int(match[3])):
                continue
            candidate = _lead(kind, remaining[:signature.start()])
            if candidate is not None:
                yield {'identity': identity(kind, match[1], signed), 'page': number, **candidate}


def find_acts(pages, available):
    """Find exact owned acts and retain unresolved candidates as observations."""
    return [lead for number, page in enumerate(pages, 1) for lead in _page_leads(page, number, available)]


def evidence(lead, edition, opening, bridge, archive):
    """Create a reproducible linked act while leaving the contest lifecycle intact."""
    proof = {'type': PROOF_TYPE, 'edition': edition['edition'], 'edition_id': edition['id'],
             'available_on': edition['available_on'], 'published_on': edition['published_on'],
             'page': lead['page'], 'pdf_sha256': edition['pdf_sha256'], 'bridge': bridge,
             'archive': archive}
    item = {'identity': lead['identity'], 'references': [opening], 'beneficiary': BENEFICIARY.copy(),
            'lifecycle': None, 'published_on': edition['published_on'],
            'source': {'url': TRF5_DIARY_FORM, 'document_digest': edition['pdf_sha256'],
                       'proof_id': digest(canonical(proof))},
            'facts': {'official_evidence_type': PROOF_TYPE, 'official_edition': edition['edition'],
                      'official_page': lead['page'], 'official_availability_date': edition['available_on'],
                      'official_progress': lead['progress']}}
    validate_evidence(item)
    return item, {'proof_id': item['source']['proof_id'], **proof}
