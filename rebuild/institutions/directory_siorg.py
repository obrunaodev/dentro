"""Read the official SIORG roster of federal executive organs and entities."""
from datetime import date
import re

from rebuild.institutions.directory_html import ListingError, identity, require
from rebuild.institutions.normalize import label
from rebuild.institutions.source import decode


LAYOUT = 'siorg_federal_executive'
ORIGIN = 'https://estruturaorganizacional.dados.gov.br'
URL = ORIGIN + '/doc/orgao-entidade.json'
UNIT = re.compile(re.escape(ORIGIN) + r'/id/unidade-organizacional/[1-9][0-9]{0,11}')
GROUPS = {'orgao': 'Órgãos', 'entidade': 'Entidades'}


def valid_policy(policy):
    """Pin the protocol to the official unpaginated current roster endpoint."""
    return (policy['url'] == URL and policy['provider'] == 'siorg'
            and policy['territory'] is None and policy['territory_kind'] == 'federal'
            and policy['groups'] == {'Órgãos': ['executive_unit'], 'Entidades': ['indirect_employer']}
            and not policy['name_rules']
            and 'root' not in policy)


def _body(raw):
    try:
        packet = decode(raw)
    except (UnicodeError, ValueError) as error:
        raise ListingError('Invalid SIORG directory JSON') from error
    require(type(packet) is dict and set(packet) == {'servico', 'unidades'},
            'Unrecognized or partial SIORG response envelope')
    service, rows = packet['servico'], packet['unidades']
    require(type(service) is dict and type(service.get('codigoErro')) is int and service['codigoErro'] == 0
            and 'ticket' in service and service['ticket'] is None and type(rows) is list and 0 < len(rows) <= 2000,
            'SIORG did not return one completed current roster')
    return rows


def _target(row):
    require(type(row) is dict, 'Invalid SIORG directory row')
    scope = []
    for key, kind in (('codigoEsfera', 'esfera'), ('codigoPoder', 'poder')):
        value = row.get(key)
        prefix = ORIGIN + '/id/' + kind + '/'
        require(isinstance(value, str) and re.fullmatch(re.escape(prefix) + r'[1-9][0-9]{0,2}', value),
                'Invalid SIORG sphere or branch identity')
        scope.append(value == prefix + '1')
    return all(scope)


def _member(row, policy, native):
    kind = row.get('codigoTipoUnidade')
    prefix = ORIGIN + '/id/tipo-unidade/'
    group = GROUPS.get(kind.removeprefix(prefix)) if isinstance(kind, str) and kind.startswith(prefix) else None
    require(group in policy['groups'] and 'dataFinalVersaoConsulta' in row and row['dataFinalVersaoConsulta'] is None,
            'Unexpected SIORG unit kind or inactive federal executive record')
    try:
        value = row.get('nome')
        name = label(value.strip() if isinstance(value, str) else value)
        started = row['dataInicialVersaoConsulta']
        start = date.fromisoformat(started)
    except (KeyError, TypeError, ValueError) as error:
        raise ListingError('Invalid SIORG institution name or revision date') from error
    require(started == start.isoformat(), 'Noncanonical SIORG revision date')
    return {'institution_id': identity(policy['provider'], native), 'native_id': native, 'name': name,
            'source_group': group, 'families': sorted(policy['groups'][group])}


def enumerate_siorg(raw, policy):
    """Accept complete current SIORG evidence and retain only federal executive members."""
    if type(policy) is not dict or not valid_policy(policy):
        raise ValueError('A reviewed SIORG federal executive policy is required')
    members, known = {}, set()
    for row in _body(raw):
        target = _target(row)
        native = row.get('codigoUnidade')
        require(isinstance(native, str) and UNIT.fullmatch(native)
                and row.get('codigoOrgaoEntidade') == native and native not in known,
                'Invalid or duplicate SIORG native institution URI')
        known.add(native)
        if target:
            result = _member(row, policy, native)
            members[result['institution_id']] = result
    require(bool(members), 'SIORG has no federal executive membership rows')
    return [members[key] for key in sorted(members)]
