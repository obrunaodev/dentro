"""Classify observed public organizer links and documents without a provider registry."""

import re
import ipaddress
import unicodedata
from urllib.parse import quote, unquote, urlparse, urlunparse

def normalized(text):
    """Normalize source labels for matching while retaining the original elsewhere."""
    return ''.join(c for c in unicodedata.normalize('NFKD', text.casefold())
                   if not unicodedata.combining(c))


def label_matches(pattern, label):
    """Match publisher vocabulary without accents while preserving regex escape semantics."""
    if not isinstance(pattern, str) or not isinstance(label, str):
        raise ValueError('Invalid publication label pattern')
    # Case-folding the regex would turn \S and \D into different operators.
    folded = ''.join(c for c in unicodedata.normalize('NFKD', pattern)
                     if not unicodedata.combining(c))
    return re.search(folded, normalized(label), re.IGNORECASE) is not None


def public_url(url):
    """Reject malformed, authenticated and nonstandard transport URLs."""
    if not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url)
        host = parsed.hostname
        if (parsed.scheme != 'https' or not host or parsed.port not in (None, 443)
                or parsed.username or parsed.password or not host.isascii()
                or re.search(r'[\s\\%]', parsed.netloc) or host.endswith(('.localhost', '.local', '.test', '.invalid', '.example'))
                or host == 'localhost' or '.' not in host):
            return False
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return True
    except ValueError:
        return False


def bank_link(url):
    """Describe a public organizer URL; provenance authorizes collection, never its brand."""
    if not isinstance(url, str):
        return None
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    # Old official notices contain HTTP links; request HTTPS and retain the literal URL.
    upgraded = urlunparse(parsed._replace(scheme='https' if parsed.scheme == 'http' else parsed.scheme,
                                         path=quote(parsed.path, safe="/%:@!$&'()*+,;=-._~")))
    if not public_url(upgraded):
        return None
    from .text_links import public_content_url
    if public_content_url(upgraded) is None:
        return None
    host = parsed.hostname.removeprefix('www.')
    return {'id': host, 'name': host, 'url': upgraded, 'discovered_url': url,
            'contest_page': parsed.path not in ('', '/', '/concursos', '/concursos/'),
            'landing_page': parsed.path in ('', '/', '/concursos', '/concursos/')}


def document_kind(url, label=''):
    """Classify linked notice, exam and key PDFs from literal path and link labels."""
    if not isinstance(url, str) or not isinstance(label, str):
        raise ValueError('Document URL and label must be strings')
    path = unquote(urlparse(url).path)
    download = (re.search(r'download|arquivo|documento|anexo|file|media', path, re.I)
                or re.search(r'(?:^|&)download=', urlparse(url).query, re.I))
    if not path.casefold().endswith('.pdf') and not download:
        return None
    text = normalized(path + ' ' + label).replace('_', ' ')
    if re.search(r'diario.{0,15}oficial|\bedicao\b', text) and not re.search(r'edital|caderno.{0,20}prova', text):
        return 'gazette_edition'
    if re.search(r'homologacao.{0,30}(?:concurso|resultado final)|resultado final.{0,30}concurso', text):
        return 'later_act'
    if re.search(r'resultad|homolog|convoca|classific|defer|indefer|isencao|(?:lista|relacao).{0,30}candidat|candidat.{0,15}apt[oa]s|habilitad|aprovad|documentacao|posse|comparecimento|heteroidentific|biopsicossocial|\bms\b|nomeacao|renuncia', text):
        return None
    if re.search(r'\btaf\b|aptidao|orientac|realizac|local de prova|cartao', text):
        return None
    if re.search(r'comunicado|informativo', text):
        return 'amendment' if re.search(r'retific|cronograma|data|reaplicac|anulac|prova|gabarito', text) else None
    if re.search(r'padrao.{0,20}resposta|espelho.{0,20}(?:correcao|resposta)', text):
        return 'answer_key'
    if re.search(r'gabarito', text) and not re.search(r'decisao|respostas?.{0,20}recurs', text):
        return 'answer_key'
    if re.search(r'retific|cronograma', text):
        return 'amendment'
    if re.search(r'\banexo\b', text) and re.search(r'quadro|cargos|empregos|vagas|programatico|atribuicoes', text):
        return 'edital'
    if re.search(r'edital', text):
        labeled_year = re.search(r'\bedital\b.*?\b\d{4}\b(.*)$', normalized(label))
        if labeled_year and labeled_year.group(1).strip(' -–—:().'):
            if not re.search(r'abertura|concurso|anexo|prorrog|validade|retific|cronograma|divulg|publicad|consolidad|vigente|disponibilizad|baixar|download', labeled_year.group(1)):
                return None
        return 'edital'
    if re.search(r'caderno|questoes|(?:^|[/ _-])prova(?:s|[ _.-])', text):
        return 'exam'
    return None


def publication_kind(pages, label=''):
    """Distinguish observed opening, annex, amendment and later acts before assessment."""
    heading = normalized(label)
    lines = [normalized(line) for line in pages[0]['text'].splitlines()[:8]] if pages else []
    later = r'resultad|homolog|convoca|nomea|torna sem efeito|cancelamento'
    if re.search(later, heading) or any(re.match(r'(?:ato de |edital de )?(?:' + later + ')', line) for line in lines):
        return 'later_act'
    if re.search(r'retific|alteracao|prorrogacao', heading) or any(re.match(r'(?:ato de )?(?:retific|alteracao|prorrogacao)', line) for line in lines):
        return 'amendment'
    if re.search(r'\banexo\b', normalized(label)):
        return 'annex'
    if re.search(r'gabarito', heading + ' ' + ' '.join(lines[:3])):
        return 'answer_key'
    if re.search(r'caderno|questoes', heading + ' ' + ' '.join(lines[:3])):
        return 'exam'
    if re.search(r'autoriza.{0,80}concurso', heading + ' ' + ' '.join(lines)):
        return 'authorization'
    text = normalized('\n'.join(page['text'] for page in pages[:3]))
    if re.search(r'abertura.{0,60}inscricoes|disposicoes preliminares|concurso publico.{0,180}provimento', text):
        return 'opening'
    return 'unclassified'
