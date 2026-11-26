"""Discover public recruitment organizers through PNCP's nationwide signed-contract index."""
from datetime import date
import json
import re
from time import monotonic
from urllib.parse import urlencode
from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import digest
from rebuild.listings.range_http import _one_request

INDEX = 'https://pncp.gov.br/api/consulta/v1/contratos'
DETAIL = 'https://pncp.gov.br/api/pncp/v1/orgaos'
PAGE_SIZE = 500
CONTROL = re.compile(r'([A-Z0-9]{12}[0-9]{2})-2-([0-9]{6,9})/([0-9]{4})')
COMPETITION = re.compile(r'\bconcurso(?:s)? publico(?:s)?\b')
ACTION = r'(?:organiza(?:cao|r)|planeja(?:mento|r)|realiza(?:cao|r)|execu(?:cao|tar)|operacionaliza(?:cao|r))'
EXECUTION = re.compile(r'\b(?:' + ACTION + r'|banca (?:examinadora|organizadora))\b')
ORGANIZES_CONTEST = re.compile(r'\b' + ACTION + r'(?:(?:,|\s+e)\s+(?:a |o )?' + ACTION
                               + r')*\s+(?:d[oe] |d[eo]s |o |um )?concursos? publicos?\b')
STAFF = re.compile(r'\b(?:efetiv[oa]s?|provimento|quadro (?:de pessoal|permanente)|empregos? publicos?|cadastro (?:de )?reserva)\b')
TEMPORARY = re.compile(r'\b(?:processo seletivo simplificado|contratacao temporaria|temporari[oa]s?|concurso cultural|rescindid[oa]|anulad[oa])\b')
ANCILLARY = re.compile(r'\b(?:locacao|hospedagem|coffee break|buffet|fornecimento de (?:lanches|alimentacao|agua)|'
                       r'seguranca patrimonial|transporte de candidatos|impressao de provas para|apoio (?:logistico|operacional) (?:a|para))\b')


def official_fetch(url, limit):
    """Read an exact PNCP URL with bounded transport and no redirect."""
    if not (url.startswith(INDEX + '?') or url.startswith(DETAIL + '/')):
        raise ValueError('Unrecognized PNCP request')
    return _one_request(url, 'GET', None, {}, limit, monotonic() + 45, contexts={},
                        idle_timeout=35, bounded_gzip=True)


def identity(row):
    """Derive the official document endpoint from the issuer and PNCP control identifier."""
    key = row.get('numeroControlePNCP') if isinstance(row, dict) else None
    match = CONTROL.fullmatch(key or '') if isinstance(key, str) else None
    issuer = row.get('orgaoEntidade') if isinstance(row, dict) else None
    if not match or int(match[2]) < 1 or not isinstance(issuer, dict) or issuer.get('cnpj') != match[1]:
        raise ValueError('Invalid PNCP contract identity')
    return key, f'{DETAIL}/{match[1]}/contratos/{match[3]}/{int(match[2])}'


def publication_page(day, number, fetch=official_fetch):
    """Read a single nationwide day page and validate count, identity and date boundaries."""
    if type(day) is not date or type(number) is not int or number < 1:
        raise ValueError('A publication day and positive page are required')
    stamp = day.strftime('%Y%m%d')
    url = INDEX + '?' + urlencode(dict(dataInicial=stamp, dataFinal=stamp, pagina=number, tamanhoPagina=PAGE_SIZE))
    response = fetch(url, 4 * 1024 * 1024)
    if response.url == url and response.status == 204 and number == 1 and not response.raw:
        return [], 0, url, digest(response.raw)
    if response.status != 200 or response.url != url:
        raise ValueError(f'PNCP index HTTP {response.status} or redirect')
    body = json.loads(response.raw)
    if not isinstance(body, dict):
        raise ValueError('Expected PNCP paginated response')
    rows, total = body['data'], body['totalRegistros']
    pages = (total + PAGE_SIZE - 1) // PAGE_SIZE if type(total) is int and total >= 0 else None
    if (pages is None or not isinstance(rows, list) or not 1 <= number <= max(1, pages)
            or body['numeroPagina'] != number or body['totalPaginas'] != pages
            or len(rows) != min(PAGE_SIZE, total - (number - 1) * PAGE_SIZE)):
        raise ValueError('Inconsistent PNCP pagination')
    ids = [identity(row)[0] for row in rows]
    if len(ids) != len(set(ids)) or any(str(r.get('dataPublicacaoPncp',''))[:10] != day.isoformat() for r in rows):
        raise ValueError('Repeated contract identity or mismatched publication day')
    return rows, total, url, digest(response.raw)


def eligibility(row):
    """Select corporate, signed public recruitment contracts and retain ambiguity as a review lead."""
    if not isinstance(row, dict) or not isinstance(row.get('tipoContrato'), dict):
        raise ValueError('Invalid PNCP contract kind')
    if row['tipoContrato'].get('id') != 1 or row.get('tipoPessoa') != 'PJ':
        return None
    obj = normalized(row.get('objetoContrato') or '')
    if not COMPETITION.search(obj) or not EXECUTION.search(obj) or TEMPORARY.search(obj) or ANCILLARY.search(obj):
        return None
    try:
        signed = date.fromisoformat(row.get('dataAssinatura') or '')
        published = date.fromisoformat((row.get('dataPublicacaoPncp') or '')[:10])
    except (TypeError, ValueError):
        return None
    tax_id = row.get('niFornecedor')
    if signed > published or not isinstance(tax_id,str) or not re.fullmatch(r'[A-Z0-9]{12}[0-9]{2}',tax_id):
        return None
    if STAFF.search(obj) and ORGANIZES_CONTEST.search(obj):
        return 'signed_recruitment_lead'
    return 'review_recruitment_scope'


def verified_lead(indexed, fetch=official_fetch):
    """Corroborate an index lead against its direct contract before handoff to source research."""
    qualification = eligibility(indexed)
    if not qualification:
        return None
    control, url = identity(indexed)
    response = fetch(url, 256 * 1024)
    if response.status != 200 or response.url != url:
        raise ValueError(f'PNCP contract HTTP {response.status} or redirect')
    row = json.loads(response.raw)
    fields = ('niFornecedor','nomeRazaoSocialFornecedor','dataAssinatura','dataPublicacaoPncp','objetoContrato')
    if (identity(row)[0] != control or eligibility(row) != qualification
            or any(indexed.get(k) != row.get(k) for k in fields)):
        raise ValueError('PNCP detail and index disagree on award or identity')
    org, unit = row['orgaoEntidade'], row.get('unidadeOrgao') or {}
    if not isinstance(unit, dict):
        raise ValueError('Invalid PNCP contracting unit')
    issuer, supplier = org.get('razaoSocial'), row.get('nomeRazaoSocialFornecedor')
    if not all(isinstance(name,str) and 1 < len(name.strip()) <= 240 for name in (issuer,supplier)):
        raise ValueError('Missing official contracting authority or organizer name')
    # Stored fields are limited to legal entities; free text can include representatives' personal data.
    return {'control':control, 'url':url, 'sha256':digest(response.raw), 'eligibility':qualification,
            'issuer_cnpj':org['cnpj'], 'issuer':issuer, 'sphere':org.get('esferaId'), 'power':org.get('poderId'),
            'unit_uf':unit.get('ufSigla'), 'unit_ibge':unit.get('codigoIbge'), 'supplier_cnpj':row['niFornecedor'],
            'supplier':supplier, 'signed_on':row['dataAssinatura'], 'published_on':row['dataPublicacaoPncp'][:10],
            'purpose_sha256':digest(row['objetoContrato'].encode())}
