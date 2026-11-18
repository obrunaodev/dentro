"""Retain corroborated joint openings when their publisher is distinct from the hiring bodies."""
import re

from rebuild.blind.handoff_html import ListingHTML, normalized
from rebuild.institutions.source import digest
from rebuild.listings.range_http import SourceFailure


HEADING = re.compile(r'edital ([a-z]{2,20}(?:/[a-z]{2,20}){1,4}) n[º°o.]?\s*0*(\d{1,6})/(20\d\d)')
PERMANENT_ROLE = re.compile(r'\bprovimento do cargo publico efetivo de ([a-z][a-z -]{1,100}?)'
                            r'(?: da carreira\b|, nos termos\b)')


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
