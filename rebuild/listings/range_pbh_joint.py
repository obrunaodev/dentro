"""Retain corroborated joint openings when their publisher is distinct from the hiring bodies."""
import re

from rebuild.blind.handoff_html import ListingHTML
from rebuild.core.text import dates, normalized
from rebuild.core.encoding import digest
from rebuild.listings.range_http import SourceFailure


HEADING = re.compile(r'edital ([a-z]{2,20}(?:/[a-z]{2,20}){1,4}) n[º°o.]?\s*0*(\d{1,6})/(20\d\d)')
PERMANENT_ROLE = re.compile(r'\bprovimento do cargo publico efetivo de ([a-z][a-z -]{1,100}?)'
                            r'(?: da carreira\b|, nos termos\b)')
DECLARATION = re.compile(r'\bpor interm[eé]dio d[ao]\s+(.{1,650}?),\s(?!(?:e\s)?d[ao]\s)'
                         r'[^.]{1,250}?\btorna p[uú]blico\b', re.I)
ISSUER = re.compile(r'([^,]+?)\s+[-–]\s+([A-Z]{2,20})(?:,\s*(?:(?:e\s+)?d[ao]\s+)?|\s+e\s+d[ao]\s+|$)')


def joint_heading(title):
    """Read all issuing acronyms and the numbered edital from a complete joint title."""
    found = HEADING.fullmatch(normalized(title))
    if found:
        bodies = found[1].split('/')
        if len(set(bodies)) == len(bodies):
            return bodies, f'{int(found[2])}/{found[3]}'
    return None


def corroborate_joint(publication, pages, raw, article, pdf_url, published):
    """Save only the opening and job title supported by both official originals."""
    heading = publication['joint']
    if not pages or not pages[0].strip() or joint_heading(pages[0].strip().splitlines()[0]) != heading:
        raise SourceFailure('active_pbh_joint_pdf_heading_unverified')
    body = publication['publisher_html']
    paragraphs = [normalized(''.join(node['text'])) for node in ListingHTML(body).nodes if node['tag'] == 'p']
    declarations = [p for p in paragraphs if 'torna publico' in p and normalized(publication['title']) in p]
    native = normalized(pages[0][:6000])
    roles = set(PERMANENT_ROLE.findall(native))
    if (len(declarations) != 1 or len(roles) != 1 or roles != set(PERMANENT_ROLE.findall(declarations[0]))
            or 'concurso publico' not in native or 'torna publico' not in native):
        raise SourceFailure('active_pbh_joint_opening_scope_unverified')
    # A publisher may announce a joint concurso for entirely different employers.
    return {'identifier': heading[1], 'issuing_acronyms': heading[0], 'publisher': publication['issuer'],
            'role_in_opening': roles.pop(), 'published_on': published, 'gazette_url': article,
            'gazette_body_digest': digest(body.encode()), 'pdf_url': pdf_url, 'pdf_digest': digest(raw)}


def joint_reference(publication, pages, raw, article, pdf_url, published, municipality):
    """Read the issuing bodies, publication department and signed role from the linked originals."""
    from rebuild.listings.faculty_specialties import _POSITIVE

    if (type(municipality) is not dict or municipality.keys() != {'name', 'ibge_code'}
            or not all(isinstance(value, str) for value in municipality.values())
            or not re.fullmatch(r'[0-9]{7}', municipality['ibge_code'])
            or normalized(municipality['name']) != 'belo horizonte'):
        raise SourceFailure('active_pbh_joint_municipality_unverified')
    proof = corroborate_joint(publication, pages, raw, article, pdf_url, published)
    first = ' '.join(pages[0][:6000].split())
    # Use the original spelling for public labels and the folded text for clause comparison.
    declaration = DECLARATION.search(first)
    issuers = [] if declaration is None else ISSUER.findall(declaration[1])
    if (declaration is None or 'municipio de belo horizonte, por intermedio' not in normalized(first)
            or ''.join(match[0] for match in ISSUER.finditer(declaration[1])) != declaration[1]
            or [acronym.lower() for _, acronym in issuers] != proof['issuing_acronyms']):
        raise SourceFailure('active_pbh_joint_named_issuers_unverified')
    role = re.search(r'\bprovimento do cargo público efetivo\s+de\s+([\w -]{2,100}?)'
                     r'(?: da carreira\b|, nos termos\b)', first, re.I)
    stamp = re.compile(re.escape(normalized(municipality['name'])) + r', \d{1,2} de [a-z]+ de 20\d\d\.?')
    signed = {value for page in pages for line in page.splitlines() if stamp.fullmatch(normalized(line))
              for value in dates(line)}
    if (role is None or normalized(role[1]) != proof['role_in_opening'] or len(signed) != 1
            or max(signed) > published or not isinstance(publication['issuer_abbreviation'], str)
            or not re.fullmatch(r'[A-Z]{2,20}', publication['issuer_abbreviation'])):
        raise SourceFailure('active_pbh_joint_signature_or_publisher_unverified')
    title = proof['role_in_opening']
    it_status = 'eligible' if _POSITIVE.search(title) else 'ineligible' if title == 'medico' else 'unresolved'
    return {**proof, 'issuers': [{'name': name, 'acronym': acronym} for name, acronym in issuers],
            'jurisdiction': 'municipal:' + municipality['ibge_code'], 'it_status': it_status,
            'publisher_acronym': publication['issuer_abbreviation'], 'signed_on': signed.pop(),
            'role_in_opening': role[1].capitalize()}
