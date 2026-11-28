"""Verify PBH-run openings against their official DOM print and published registration window."""
import re

from rebuild.blind.handoff_html import ListingHTML
from rebuild.core.text import dates, normalized
from rebuild.listings.range_http import SourceFailure


STAMP = r'(\d{1,2} de [a-z]+ de 20\d\d)'
REGISTRATION = re.compile(
    r'\b(?:periodo das|periodo de inscricoes no concurso publico: das) 00h00 do dia '
    r'(\d{2}/\d{2}/\d{4}) as 23h59 do dia (\d{2}/\d{2}/\d{4})\b'
)


def signed_municipal_opening(pages, identifier, published, issue, article, label):
    """Read the signature date separately from the issue date in a self-run opening."""
    if not 1 <= len(pages) <= 100:
        raise SourceFailure('active_pbh_dom_print_size_unverified')
    opening = normalized(pages[0])
    name = normalized(issue['issuer'])
    abbreviation = normalized(issue['issuer_abbreviation'] or '')
    if not re.fullmatch('[a-z]{2,12}', abbreviation):
        raise SourceFailure('active_pbh_dom_print_issuer_unverified')
    issue_line = re.search(r'\bedicao: \d+ \|[^|]+\|[^|]+\| publicada em: (\d{2}/\d{2}/\d{4})\b', opening)
    declaration = re.search(r'\bmunicipio de belo horizonte, por intermedio da ' + re.escape(name)
                            + r', .{1,380}torna publico que estarao abertas, .{1,150}inscricoes para o concurso publico\b',
                            opening)
    number = r'0*' + re.escape(identifier)
    heading = re.search(r'\bedital: edital ' + number + r'\b.{1,180}' + abbreviation + ' - '
                        + re.escape(name) + r' edital ' + number + r'\b', opening)
    if not (issue_line and dates(issue_line[1]) == {published} and heading and declaration
            and re.search(r'\b' + re.escape(label) + r'$', name)):
        raise SourceFailure('active_pbh_dom_print_opening_unverified')
    _verify_publisher_declaration(issue, declaration[0])
    signatures = set()
    for index, page in enumerate(pages, 1):
        line = re.search(re.escape(article) + r'\s+(\d+)/(\d+)\s*$', page)
        if line is None or (int(line[1]), int(line[2])) != (index, len(pages)):
            raise SourceFailure('active_pbh_dom_print_page_unverified')
        signed = re.findall(r'\bbelo horizonte, ' + STAMP + r'[. ]+[^.]{1,100}?' + re.escape(name) + r'\b',
                            normalized(page))
        signatures.update(stamp for match in signed for stamp in dates(match))
    if len(signatures) != 1 or max(signatures) > published:
        raise SourceFailure('active_pbh_dom_print_signature_unverified')
    return signatures.pop()


def _verify_publisher_declaration(issue, declaration):
    html = issue['publisher_html']
    if not isinstance(html, str) or not 0 < len(html) <= 2_000_000:
        raise SourceFailure('active_pbh_dom_opening_body_unverified')
    paragraph = [normalized(''.join(node['text'])) for node in ListingHTML(html).nodes
                 if node['tag'] == 'p' and node['text']]
    if len([text for text in paragraph if text.startswith('o ' + declaration)]) != 1:
        raise SourceFailure('active_pbh_dom_opening_body_unverified')


def status_from_detail(item, pages, publication_id, http_receipts):
    """Corroborate the current portal schedule against the self-run opening."""
    from rebuild.listings.range_active_index import _status_date

    period = item['detail'].get('registration_period')
    matches = {tuple(next(iter(dates(stamp))) for stamp in pair)
               for page in pages for pair in REGISTRATION.findall(normalized(page))}
    if not period or matches != {tuple(period)}:
        raise SourceFailure('active_pbh_registration_period_unverified')
    sources = [{'url': item['url'], 'sha256': item['detail']['sha256'], 'phase': 'registration_period'}]
    day = _status_date({'receipts': sources}, http_receipts)
    if day > period[1]:
        raise SourceFailure('active_pbh_ongoing_status_unqualified')
    return {'kind': 'official_portal_registration', 'status': 'ongoing',
            'registration': 'scheduled' if day < period[0] else 'open',
            'source_id': int(publication_id), 'receipts': sources}
