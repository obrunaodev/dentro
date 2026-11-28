"""Qualify the latest comparable Banco Central role from first-party archive and statute."""
from datetime import date
from html.parser import HTMLParser
import re
from urllib.parse import quote, urlencode, urlsplit
from uuid import UUID

from rebuild.core.text import dates, normalized
from rebuild.events.historical_it_evidence import validate_history_it
from rebuild.institutions.source import decode
from rebuild.core.encoding import canonical, digest
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_court_dspace import _RetainedCourtFetch
from rebuild.listings.range_http import MIB, SourceFailure

BCB = 'https://www.bcb.gov.br'
LAW = 'https://www2.camara.leg.br/legin/fed/lei/2025/lei-15141-2-junho-2025-797540-normaatualizada-pl.html'
ARCHIVE = BCB + '/api/paginasite/sitebcb/acessoinformacao/concursospublicos'
CONTENT = BCB + '/api/servico/sitebcb/conteudosite'
LIST = BCB + '/api/servico/sitebcb/cronologicodados/flat'
HOSTS = ('www.bcb.gov.br', 'www2.camara.leg.br')
_IT = re.compile(r'^\s*(?:\d+(?:\.\d+)*\s+)?CARGO \d+:\s*(ANALISTA|AUDITOR)\s*[–-]\s*ÁREA:\s*'
                 r'(TECNOLOGIA DA INFORMAÇÃO)\s*$', re.I | re.M)
_FORMAL_RENAME = re.compile(r'a partir de (\d{1,2}(?:º)? de [a-z]+ de \d{4}), o cargo de analista do banco central '
                            r'do brasil, da carreira de especialista do banco central do brasil, passa a '
                            r'denominar-se auditor do banco central do brasil\.')


class _Archive(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.links, self.cards, self.digital_lists = set(), [], []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == 'a' and fields.get('href'):
            self.links.add(fields['href'])
        if tag == 'bcb-accordion-page':
            caption, body = fields.get('[card_header]', ''), fields.get('[card_body]', '')[:4096]
            caption = normalized(caption.strip(" '"))
            self.cards.append((caption, normalized(body)))
            token = re.search(r'\[identificador\]=[^A-Za-z0-9]{1,16}([a-z0-9_]{2,64})', body)
            if token:
                self.digital_lists.append((caption, token[1]))


class _Statute(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.paragraphs, self.parts = [], None
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, _attrs):
        if tag == 'p':
            self.parts = []

    def handle_endtag(self, tag):
        if tag == 'p' and self.parts is not None:
            self.paragraphs.append(normalized(''.join(self.parts)))
            self.parts = None

    def handle_data(self, data):
        if self.parts is not None:
            self.parts.append(data)


def _read(fetch, url, parent, limit, medium):
    response = fetch(url, parent=parent, limit=limit)
    if response.url != url or response.status != 200 or not 0 < len(response.raw) <= limit:
        raise SourceFailure('bcb_history_source_not_direct')
    # Retained replay can rediscover JSON by decoding the pinned bytes.
    if medium != 'application/json' and response.headers.get('content-type', '').partition(';')[0] != medium:
        raise SourceFailure('bcb_history_source_media_differs')
    return response.raw


def _archive(fetch, authorization):
    raw = _read(fetch, ARCHIVE, authorization['source']['url'], MIB, 'application/json')
    page = decode(raw)
    if not isinstance(page, dict) or page.get('metatags', {}).get('Titulo') != 'Concursos públicos':
        raise SourceFailure('bcb_history_archive_unverified')
    archive = _Archive(page['conteudo'])
    if authorization['source']['url'] not in archive.links:
        raise SourceFailure('bcb_history_archive_lacks_exact_authorization')
    found = set()
    for _caption, body in archive.cards:
        found.update(re.findall(r'o concurso mais recente para o cargo (?:entao denominado |de )(analista|auditor) '
                                r'foi regido pelo edital de abertura publicado em (20[0-9]{2})\.', body))
    if len(found) != 1:
        raise SourceFailure('bcb_history_latest_comparable_notice_unverified')
    role, year = found.pop()
    if int(year) >= int(authorization['published_on'][:4]):
        raise SourceFailure('bcb_history_notice_is_not_previous')
    lists = {token for caption, token in archive.digital_lists if caption == role}
    if len(lists) != 1:
        raise SourceFailure('bcb_history_latest_comparable_list_unverified')
    return role, int(year), lists.pop(), digest(raw)


def _opening(fetch, role, year, token):
    query = CONTENT + '?' + urlencode({'identificador': token})
    raw = _read(fetch, query, ARCHIVE, MIB, 'application/json')
    listing, = decode(raw)['conteudo']
    tronco = listing['tronco']
    guide = str(UUID(listing['guidLista']))
    if tronco != 'acessoinformacao' or guide != listing['guidLista']:
        raise SourceFailure('bcb_history_list_locator_unqualified')
    list_url = LIST + '?' + urlencode({'tronco': tronco, 'guidLista': guide,
                                     'ordem': 'DataPrimeiraPublicacao desc, DataPrimeiraPublicacao desc'})
    indexed = _read(fetch, list_url, query, MIB, 'application/json')
    candidates = [row for row in decode(indexed)['conteudo'] if re.search(
        rf'abertura de concurso publico para provimento de cargos de {role} do banco central do brasil\b',
        normalized(row['titulo'])) and row['DataPublicacao'].startswith(f'{year}-')]
    if len(candidates) != 1:
        raise SourceFailure('bcb_history_opening_identity_ambiguous')
    row = candidates[0]
    path = row['Url']
    prefix = '/content/acessoinformacao/'
    if (not path.startswith(prefix) or not path.lower().endswith('.pdf') or path != row['arquivo']['ServerRelativeUrl']
            or any(part in ('.', '..') for part in path.split('/')) or urlsplit(path).query):
        raise SourceFailure('bcb_history_opening_path_unverified')
    url = BCB + quote(path, safe='/-._~')
    return url, list_url, (digest(raw), digest(indexed))


def classify_bcb_history(fetch, authorization, roles, deadline):
    """Prove a past IT allocation without setting current IT eligibility."""
    if (authorization['lifecycle'] != 'authorized'
            or 'auditor do banco central do brasil' not in {normalized(role) for role in roles}):
        return []
    previous, year, token, archive_digest = _archive(fetch, authorization)
    url, list_url, index_digests = _opening(fetch, previous, year, token)
    raw = _read(fetch, url, list_url, 5 * MIB, 'application/pdf')
    pages = _pdf_text(raw, deadline)
    heading = normalized(pages[0][:6500])
    if (not re.match(r'banco central do brasil(?: \(bcb\))? concurso publico para o provimento de vagas', heading)
            or f'{previous} do banco central do brasil' not in heading
            or f'de {year}' not in heading
            or not re.search(r'lei n[º°o.]?\s*9\.650', heading)):
        raise SourceFailure('bcb_history_original_opening_unverified')
    lines = [m[0].strip() for m in _IT.finditer('\n'.join(pages[:5])) if normalized(m[1]) == previous]
    if len(set(lines)) != 1:
        raise SourceFailure('bcb_history_it_allocation_unverified')
    legal = _read(fetch, LAW, ARCHIVE, 4 * MIB, 'text/html')
    clauses = [m for paragraph in _Statute(legal.decode('utf-8')).paragraphs if (m := _FORMAL_RENAME.search(paragraph))]
    if len(clauses) != 1:
        raise SourceFailure('bcb_history_legal_career_continuity_unverified')
    changed, = dates(clauses[0][1].replace('º', ''))
    effective = date.fromisoformat(changed)
    comparator = date(year, 12, 31)
    if (effective > date.fromisoformat(authorization['published_on'])
            or (previous == 'analista' and comparator >= effective)
            or (previous == 'auditor' and comparator < effective)):
        raise SourceFailure('bcb_history_legal_career_dates_unverified')
    row = {'role_title': ' '.join(lines[0].split()), 'exam_year': year, 'source_url': url,
           'document_digest': digest(raw), 'proof_id': digest(canonical(
               [authorization['source']['document_digest'], archive_digest, *index_digests,
                digest(legal), clauses[0][0], url, digest(raw), lines[0]]))}
    return validate_history_it([row])


def replay_bcb_history(requests, bodies, authorization, roles, deadline):
    """Verify identical historical classification from retained official request edges."""
    fetch = _RetainedCourtFetch(requests, bodies, bodies, HOSTS)
    return classify_bcb_history(fetch, authorization, roles, deadline)
