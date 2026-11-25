"""Describe supported municipal diary archive families from verified scope data."""

import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.listings.scope_policy import applicable

_DIGITALIZA = 'digitaliza-institucional.s3.us-east-2.amazonaws.com'


def profile(scope, city, root):
    """Build one scoped reader from its official archive URL and municipality."""
    if not applicable(scope) or not scope.startswith('municipal:'):
        raise ValueError('An applicable municipal scope is required')
    parts = urlsplit(root)
    if (parts.scheme != 'https' or not parts.hostname
            or not parts.hostname.endswith(('.mg.gov.br','.mg.leg.br'))
            or parts.netloc != parts.hostname or parts.query or parts.fragment):
        raise ValueError('A reviewed Minas Gerais archive URL is required')
    branch = scope.split(':')[1]
    city = normalized(city)
    if not city:
        raise ValueError('The official municipality name is required')
    branch_pattern = (r'(?:poder executivo|prefeitura municipal|prefeito municipal)' if branch=='executive'
                      else r'(?:poder legislativo|camara municipal)')
    reader = {'adapter':'portal','protocol':'municipal-dated-edition','hosts':[parts.hostname],
              'publisher':city,'printed_power':branch_pattern}
    if parts.path == '/portal/diario-oficial':
        return dict(reader,format='pdfjs_edition',edition_link=re.escape(root)+r'/ver/[0-9]+/?',
                    listing_number=r'edicao n[º°o.]?\s*([0-9]+)',
                    original_link=r'https://'+re.escape(parts.hostname)+r'/uploads/[^/?#]+[.]pdf')
    if parts.path == '/diario-oficial':
        return dict(reader,format='dated_rows',edition_row_class='portal-diario-card',
                    edition_link=r'https://'+re.escape(parts.hostname)+r'/app/diarios/[^/?#]+[.]pdf',
                    listing_number=r'edicao n[º°o.]?\s*([0-9]+)',printed_number=r'edicao n[º°o.]?\s*{number}\b')
    if parts.path == '/diariooficial':
        storage = 'ecrie.com.br'
        reader['hosts'].append(storage)
        if branch == 'executive':
            reader['printed_power'] = r'(?:diario do executivo|poder executivo)'
        return dict(reader,format='dated_rows',edition_row_class='list-item',
                    edition_link=r'https://ecrie[.]com[.]br/Sistema/Conteudos/DiarioOficial/upload/ASS_u_[0-9]+_[0-9]+[.]pdf',
                    listing_number=r'edicao n[º°o.]?\s*([0-9]+)',printed_number=r'edicao n[º°o.]?\s*{number}\b')
    if parts.path != '/diarios-oficiais':
        raise ValueError('Unsupported municipal diary archive family')
    slug = re.sub('[^a-z0-9]+','-',city)
    tenant = r'(?:municipio|prefeitura-municipal)-' if branch=='executive' else 'camara-municipal-'
    reader['hosts'].append(_DIGITALIZA)
    return dict(reader,format='dated_rows',
                edition_link=r'https://'+re.escape(_DIGITALIZA)+'/'+tenant+'d[aeo]-'+slug+r'/diario/[^/?#]+[.]pdf',
                listing_number=r'edicao\s+n[º°o.]?\s*([0-9]+)',printed_number=r'\bn[º°o.]?\s*{number}\b')


def html_profile(scope, city, root):
    """Build the issuer checks for a reviewed municipal Diário article archive."""
    if not applicable(scope) or not scope.startswith('municipal:'):
        raise ValueError('An applicable municipal scope is required')
    parts = urlsplit(root)
    if (parts.scheme!='https' or not parts.hostname
            or not parts.hostname.endswith(('.mg.gov.br','.mg.leg.br'))
            or parts.netloc!=parts.hostname or parts.query or parts.fragment or parts.path!='/diario-oficial'):
        raise ValueError('A reviewed Minas Gerais article archive URL is required')
    city=normalized(city)
    if not city:
        raise ValueError('The official municipality name is required')
    executive=scope.split(':')[1]=='executive'
    stem='prefeitura' if executive else 'camara'
    authority=r'(?:prefeit[ao] municipal|prefeitura(?: municipal)?|municipio)' if executive else r'camara municipal'
    return {'adapter':'portal','protocol':'municipal-html-diary','hosts':[parts.hostname],
            'publisher_names':[stem+' de '+city,stem+' municipal de '+city],
            'issuer_pattern':r'\b'+authority+r' d[aeo] '+re.escape(city)+r'(?=\s*[-/]\s*mg\b|[,.;:]|$)'}
