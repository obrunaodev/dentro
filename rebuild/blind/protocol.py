"""Validate publisher identity at anonymous-token and edition-reader boundaries."""
from urllib.parse import urlsplit

TOKEN_URL = 'https://www.jornalminasgerais.mg.gov.br/api/v1/Autenticacao/Autenticar'


def needs_portal_token(url):
    """Limit the public session token to the exact publisher API origin."""
    parsed = urlsplit(url)
    return (parsed.scheme == 'https' and parsed.hostname == 'www.jornalminasgerais.mg.gov.br'
            and parsed.port is None and parsed.username is None and parsed.password is None
            and parsed.path.startswith('/api/v1/') and url != TOKEN_URL)


def section_matches(requested, returned):
    """Accept the requested section and its explicitly grouped extra editions only."""
    requested = requested.upper()
    sections = returned.upper().split(',')
    if not requested.endswith('E'):
        return sections == [requested]
    return (sections[0] == requested
            and all(section == requested or section.startswith(requested[:3] + '_EXTRA_')
                    for section in sections))


def caderno_matches(date, identity, label, body):
    """Require a returned PDF to match the requested date and caderno identity."""
    if not isinstance(body, dict) or not isinstance(body.get('cadernos'), list):
        return False
    return (body.get('dataPublicacao', '')[:10] == date
            and any(isinstance(item, dict) and item.get('id') == identity
                    and item.get('descricao') == label for item in body['cadernos'])
            and isinstance(body.get('arquivoCadernoPrincipal'), dict)
            and body['arquivoCadernoPrincipal'].get('descricaoCaderno') == label)
