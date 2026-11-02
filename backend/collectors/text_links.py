"""Recover literal public URLs from official HTML and PDF text without inventing paths."""

import re
from urllib.parse import urlsplit, urlunsplit

URL = re.compile(r'(?P<prefix>https?\s*:\s*/\s*/|www\s*\.\s*)'
                 r'(?P<host>[A-Za-z0-9-]+(?:\s*\.\s*[A-Za-z0-9-]+)+)'
                 r'(?P<path>/[^\s<>"\]})]*)?', re.I)
PRIVATE = re.compile(r'(?:^|[/_.-])(?:login|logon|inscri[cç][aã]o|inscricoes|inscricao|candidato|'
                     r'areadocandidato|area-do-candidato|consulta(?:resu[a-z]*)|boletim(?![-_/]oficial(?:$|[/_.?=-]))|boleto|recurso|'
                     r'senha|autenticacao|auth|posse)(?:$|[/_.?=-])', re.I)


def text_links(text):
    """Return observed URL text and its conservative whitespace reconstruction."""
    if not isinstance(text, str):
        raise ValueError('Invalid source text')
    links = []
    for match in URL.finditer(text):
        literal = match.group().rstrip('.,;:')
        prefix = re.sub(r'\s', '', match['prefix'])
        host = re.sub(r'\s', '', match['host'])
        path = (match['path'] or '').rstrip('.,;:')
        scheme = 'http://' if prefix.lower().startswith('http://') else 'https://'
        url = (scheme + ('www.' if prefix.lower().startswith('www') else '')
               + host + path)
        links.append({'url': url, 'literal': literal,
                      'evidence': text[max(0, match.start() - 180):min(len(text), match.end() + 180)],
                      'reconstructed': url != literal})
    return links


def public_content_url(url):
    """Upgrade an observed institutional URL and exclude personal candidate workflows."""
    if not isinstance(url, str):
        return None
    try:
        parsed = urlsplit(url)
        from .authority import source_host
        if source_host(url) is None:
            return None
        notice_pdf = (parsed.path.lower().endswith('.pdf')
                      and re.search(r'edital|anexo|prova|gabarito|retifica', parsed.path, re.I))
        if (PRIVATE.search(parsed.path) and not notice_pdf) or any(key in parsed.query.casefold()
                                              for key in ('cpf=', 'senha=', 'password=', 'token=')):
            return None
        if parsed.scheme == 'http':
            url = urlunsplit(parsed._replace(scheme='https', fragment=''))
        from .publication_links import embedded_pdf_url
        resolved = embedded_pdf_url(url)
        return public_content_url(resolved) if resolved != url else url
    except ValueError:
        return None
