"""Read exact municipal issuer and printer identifiers from Jornal Minas Gerais."""

from datetime import date
from functools import lru_cache
import re

from rebuild.blind.handoff_html import dates, normalized
from rebuild.institutions.source import canonical, digest
from rebuild.listings.amm_mg_issuer_coverage import locations
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_gazettes import pdf_from_edition
from rebuild.listings.range_http import retain


ROOT = 'https://www.jornalminasgerais.mg.gov.br/'
ROOT_ID = {'id': 'jmg-municipal-print', 'scope': 'jmg-municipal', 'branch': 'shared',
           'kind': 'publication_directory'}
PROTOCOL = 'jmg-municipal-print'
PROOF = 'jmg_municipal_caderno_printed_issuer'
TITLE = 'Diário dos Municípios Mineiros'
PROFILE = {'adapter': 'mg-jornal', 'protocol': PROTOCOL, 'hosts': ['www.jornalminasgerais.mg.gov.br'],
           'bearer_hosts': ['www.jornalminasgerais.mg.gov.br'],
           'token_paths': ['/api/v1/Autenticacao/Autenticar'],
           'reader_path': '/api/v1/Jornal/'}
_DETAIL = ROOT + 'api/v1/Jornal/ObterEdicaoPorId/'
_BRANCHES = {'camara municipal': 'legislative', 'prefeitura municipal': 'executive'}
_CODE = re.compile(r'[0-9]{1,3}(?:[.,][0-9]+)? cm -[0-9]{1,2} ([1-9][0-9]{5,8}) - [1-9][0-9]*')
_HASH = re.compile('[a-f0-9]{64}')
_RECRUITMENT = re.compile(r'\b(?:concursos? publicos?|processos? seletivos?)\b')


@lru_cache(maxsize=1)
def _municipalities():
    return {normalized(city): scope.split(':')[-1] for scope, (city, _) in locations().items()}


def _office(text, branch, city):
    authority = r'camara municipal' if branch == 'legislative' else r'(?:prefeitura municipal|municipio)'
    return re.search(r'\b' + authority + r' d[aeo]s? ' + re.escape(city)
                     + r'(?=\s*(?:[,.;:/)]|[-–—]\s*mg\b|$))', text)


def _sections(pages, names):
    city, branch, direct, start = None, None, False, 0
    content = []
    for number, page in enumerate(pages, 1):
        lines = [normalized(line) for line in page.splitlines() if line.strip()]
        for index, line in enumerate(lines):
            following = lines[index + 1] if index + 1 < len(lines) else ''
            if line in names:
                city, branch, direct = line, None, following in _BRANCHES
            elif city and line in _BRANCHES:
                if not (direct and branch is None or index and _CODE.fullmatch(lines[index - 1])):
                    city, branch, direct = None, None, False
                    continue
                branch, start, content = _BRANCHES[line], number, []
            elif branch and (printed := _CODE.fullmatch(line)):
                text = ' '.join(content)
                # Following offices under a city heading also need their own exact name in the act.
                if content and (direct or _office(text, branch, city)):
                    yield city, branch, start, printed[1], text
                branch, direct = None, False
            elif branch:
                content.append(line)


def print_evidence(pages, day, places=None):
    """Match exact printed headings, branch labels, and completed printer identifiers."""
    if not pages or not pages[0].splitlines():
        raise ValueError('Jornal Minas Gerais municipal caderno is empty')
    lines = pages[0].splitlines()
    cover = normalized(' '.join(lines[:45]))
    if (dates(lines[0]) != {day.isoformat()} or normalized(TITLE) not in cover
            or 'www.jornalminasgerais.mg.gov.br' not in cover
            or not re.search(rf'\b{len(pages)} paginas?\b', normalized(lines[0]))):
        raise ValueError('Jornal Minas Gerais municipal caderno cover differs from the requested day')
    names = _municipalities() if places is None else {
        normalized(city): scope.split(':')[-1] for scope, (city, uf) in places.items()
        if scope.startswith('municipal:') and uf == 'MG' and scope.split(':')[2] == '31'
    }
    issuers, leads = {}, []
    for city, branch, page, code, text in _sections(pages, names):
        scope = f'municipal:{branch}:31:{names[city]}'
        evidence = {'scope': scope, 'city': city, 'branch': branch, 'page': page, 'article_code': code}
        issuers.setdefault(scope, evidence)
        if _RECRUITMENT.search(text):
            leads.append(evidence)
    return issuers, leads


def document(edition, day, raw, deadline):
    """Verify the dated archive envelope and read the complete original printed caderno."""
    identity, count = edition.get('id'), edition.get('pdf_expected_pages')
    if type(identity) is not int or identity <= 0 or type(count) is not int or count <= 0:
        raise ValueError('Jornal Minas Gerais municipal caderno metadata differs')
    expected = _DETAIL + str(identity)
    if (edition.get('url') != expected or edition.get('pdf_url') != expected
            or edition.get('title') != TITLE or edition.get('date') != day.isoformat()
            or edition.get('pdf_page_offset') != 0):
        raise ValueError('Jornal Minas Gerais municipal caderno identity differs')
    pdf = pdf_from_edition(raw, edition)
    pages = _pdf_text(pdf, deadline, raw_order=True)
    if len(pages) != count:
        raise ValueError('Jornal Minas Gerais municipal caderno is missing pages')
    issuers, leads = print_evidence(pages, day)
    return {'url': expected, 'date': day.isoformat(), 'caderno': edition['id'], 'pdf_sha256': digest(pdf),
            'source_sha256': digest(raw), 'pages': len(pages), 'issuers': issuers, 'leads': leads}


def capture(result, root, day, fetch, deadline):
    """Read the municipal caderno from the exact publisher response already acquired."""
    if root != ROOT:
        raise ValueError('Unexpected Jornal Minas Gerais municipal archive root')
    result['editions'] = [e for e in result['editions'] if e['title'] == TITLE]
    for edition in result['editions']:
        try:
            response = fetch.acquired(edition['url'])
            if response is None:
                raise ValueError('Jornal Minas Gerais municipal caderno response unavailable')
            doc = document(edition, day, response.raw, deadline)
            result.setdefault('municipal_originals', []).append(doc)
            result['archive_coverage'] = [{'date': doc['date'], 'sha256': doc['source_sha256']}]
            result['publications'].extend({'kind': 'page_lead', 'url': doc['url'], 'date': doc['date'], **lead}
                                          for lead in doc['leads'])
        except (OSError, ValueError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'url': edition['url'], 'date': day.isoformat()})
    return result


def _checkpoint(target, day, inputs, receipt, payload):
    expected = [ROOT_ID, ROOT, PROFILE, day.isoformat()]
    return ([target[k] for k in ('root', 'url', 'profile')] == expected[:3] and payload.get('root') == ROOT_ID
            and payload.get('root_url') == ROOT and payload.get('adapter') == PROFILE['adapter']
            and payload.get('day') == day.isoformat() and inputs == digest(canonical(expected))
            and receipt == digest(canonical(payload)))


def _valid_scope(scope, issuer, places, pages):
    place = places.get(scope)
    page, article = issuer.get('page'), issuer.get('article_code')
    return (place and place[1] == 'MG' and scope.startswith('municipal:') and scope.split(':')[2] == '31'
            and issuer.get('scope') == scope and issuer.get('branch') == scope.split(':')[1]
            and issuer.get('city') == normalized(place[0]) and type(page) is int and 1 <= page <= pages
            and isinstance(article, str) and re.fullmatch(r'[1-9][0-9]{5,8}', article))


def witnesses(day, payload, places=None):
    """Yield only current exact caderno issuers with an acquired dated archive envelope."""
    places = locations() if places is None else places
    requests = {(r.get('url'), r.get('parent'), r.get('sha256')) for r in payload.get('requests', ())
                if r.get('status') == 200 and r.get('method') == 'GET' and r.get('sha256')}
    listing = ROOT + 'api/v1/Jornal/ObterEdicaoPorDataPublicacao?dataPublicacao=' + day.isoformat()
    if (not any(url == ROOT and parent is None for url, parent, _ in requests)
            or not any(url == listing for url, _, _ in requests)):
        return
    for doc in payload.get('municipal_originals', ()):
        if (doc['date'] != day.isoformat() or type(doc['caderno']) is not int or doc['caderno'] <= 0
                or doc['url'] != _DETAIL + str(doc['caderno']) or not _HASH.fullmatch(doc['pdf_sha256'])
                or (doc['url'], listing, doc['source_sha256']) not in requests):
            continue
        for scope, issuer in doc['issuers'].items():
            if _valid_scope(scope, issuer, places, doc['pages']):
                yield scope, {'root': ROOT, 'verification': PROOF, **issuer, 'day': doc['date'],
                              'caderno': doc['caderno'], 'original_url': doc['url'],
                              'original_sha256': doc['pdf_sha256'], 'envelope_sha256': doc['source_sha256']}


def attest(target, day, inputs, receipt, payload, proofs, places):
    """Attribute a checked municipal caderno only to its current witnessed issuers."""
    if payload.get('state') != 'checked' or payload.get('gaps') != [] or not _checkpoint(target, day, inputs, receipt, payload):
        return
    registered = {scope: proof for scope, checksum, proof in proofs if checksum == digest(canonical(proof))
                  and proof.get('root') == ROOT and proof.get('verification') == PROOF
                  and _valid_scope(scope, proof, places, 4096)}
    for scope, current in witnesses(day, payload, places):
        proof = registered.get(scope)
        if proof and ((proof['day'], proof['caderno']) != (current['day'], current['caderno']) or proof == current):
            yield scope, current['original_url'], current['original_sha256'], current['page']


def register(connection, day, rows):
    """Register only independently inventoried municipal issuer witnesses."""
    from rebuild.listings.source_url_registry import _record

    key = 'jmg-municipal:' + digest(ROOT.encode())
    added = []
    with connection.transaction():
        connection.execute('SELECT pg_advisory_xact_lock(1313093)')
        known = {scope for scope, in connection.execute("""SELECT DISTINCT scope FROM
            public.dentro_iaia_official_source_history WHERE kind='diario' AND url=%s
            AND evidence->>'verification'=%s""", (ROOT, PROOF))}
        for scope, proof in rows:
            if scope not in known:
                _record(connection, [scope], 'diario', key, day, ROOT, proof)
                known.add(scope)
                added.append(scope)
    return added


def register_checkpoint(connection, day, target, saved):
    """Record a scoped municipal print when its scheduled checkpoint preserves its authority."""
    if saved is not None:
        _, inputs, receipt, payload = saved
        if payload.get('state') in ('checked', 'partial') and _checkpoint(target, day, inputs, receipt, payload):
            register(connection, day, witnesses(day, payload))
