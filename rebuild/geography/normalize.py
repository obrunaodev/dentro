"""Validate official territory snapshots before any PostgreSQL mutation."""
from datetime import date, datetime, timedelta, timezone
import re

from rebuild.geography.source import BASE, CAPTURE_SECONDS, CLOCK_TOLERANCE_SECONDS, MAX_RESPONSE, MAX_SNAPSHOT, REQUEST_TIMEOUT, decode
from rebuild.core.encoding import canonical, digest


def code(value, width):
    """Normalize a numeric IBGE identity without names or legal classification."""
    if type(width) is not int or type(value) not in (int, str):
        raise ValueError('Invalid IBGE code')
    if isinstance(value, str) and not re.fullmatch(r'[0-9]{1,12}', value):
        raise ValueError('Invalid IBGE code')
    normalized = str(int(value))
    if not normalized.isdigit() or len(normalized) != width:
        raise ValueError('Invalid IBGE code width')
    return normalized


def label(value):
    """Validate a bounded source label without deriving identity from it."""
    if not isinstance(value, str) or not 1 <= len(value) <= 240 or value != value.strip():
        raise ValueError('Invalid source label')
    if any(ord(character) < 32 for character in value):
        raise ValueError('Invalid source label control character')
    return value


def object_row(value, required):
    """Validate the required shape at a source-object boundary."""
    if not isinstance(value, dict) or not set(required).issubset(value):
        raise ValueError('Incomplete IBGE object')
    return value


def indexed(rows, key, width):
    """Index a nonempty source listing while rejecting duplicate identities."""
    if not isinstance(rows, list) or not 1 <= len(rows) <= 20000:
        raise ValueError('Invalid IBGE listing')
    result = {}
    for row in rows:
        object_row(row, (key,))
        identity = code(row[key], width)
        if identity in result:
            raise ValueError('Duplicate IBGE identity')
        result[identity] = row
    return result


def documents(snapshot):
    """Validate exact raw hashes, official source URLs and retrieval timestamps."""
    object_row(snapshot, ('schema_version', 'documents'))
    if type(snapshot['schema_version']) is not int or snapshot['schema_version'] != 1:
        raise ValueError('Unsupported geography snapshot')
    if not isinstance(snapshot['documents'], list) or not 4 <= len(snapshot['documents']) <= 103:
        raise ValueError('Invalid source document set')
    result, dates = {}, []
    for document in snapshot['documents']:
        object_row(document, ('url', 'retrieved_at', 'sha256', 'body', 'etag', 'last_modified'))
        url, body = document['url'], document['body']
        if (not isinstance(url, str) or not url.startswith(BASE)
                or url.removeprefix(BASE) in result or not isinstance(body, str)):
            raise ValueError('Invalid or duplicate official source')
        raw = body.encode('utf-8')
        if len(raw) > MAX_RESPONSE or digest(raw) != document['sha256']:
            raise ValueError('Source bytes do not match provenance')
        for header in ('etag', 'last_modified'):
            if document[header] is not None and (not isinstance(document[header], str) or len(document[header]) > 1024):
                raise ValueError('Invalid source validator metadata')
        if not isinstance(document['retrieved_at'], str):
            raise ValueError('Invalid source retrieval date')
        date = datetime.fromisoformat(document['retrieved_at'])
        if date.tzinfo is None or date.utcoffset() != timezone.utc.utcoffset(date):
            raise ValueError('UTC source retrieval date required')
        if date > datetime.now(timezone.utc) + timedelta(seconds=CLOCK_TOLERANCE_SECONDS):
            raise ValueError('Future source retrieval date rejected')
        dates.append(date)
        result[url.removeprefix(BASE)] = decode(raw)
    if len(canonical(snapshot)) > MAX_SNAPSHOT:
        raise ValueError('Snapshot exceeds total byte cap')
    if (max(dates) - min(dates)).total_seconds() > CAPTURE_SECONDS + REQUEST_TIMEOUT:
        raise ValueError('Source cohort exceeds bounded capture interval')
    return result, min(dates), max(dates)


def classifications(raw):
    """Load the reviewed legal exceptions separately from geographic identity."""
    value = decode(raw)
    object_row(value, ('schema_version', 'evidence_url', 'evidence_checked_on', 'rule', 'exceptions'))
    if (type(value['schema_version']) is not int or value['schema_version'] != 1
            or not isinstance(value['evidence_url'], str)
            or not value['evidence_url'].startswith('https://www.ibge.gov.br/')
            or not isinstance(value['evidence_checked_on'], str)
            or not isinstance(value['rule'], str) or not value['rule']):
        raise ValueError('Invalid classification provenance')
    date.fromisoformat(value['evidence_checked_on'])
    if not isinstance(value['exceptions'], list):
        raise ValueError('Invalid classification exceptions')
    result = {}
    allowed = {'uf': ('federal_district',), 'locality': ('federal_district_locality', 'state_district')}
    for entry in value['exceptions']:
        object_row(entry, ('level', 'ibge_code', 'kind'))
        level = entry['level']
        if (not isinstance(level, str) or not isinstance(entry['kind'], str)
                or level not in allowed or entry['kind'] not in allowed[level]):
            raise ValueError('Invalid territorial classification')
        identity = (level, code(entry['ibge_code'], 2 if level == 'uf' else 7))
        if identity in result:
            raise ValueError('Duplicate classification exception')
        result[identity] = entry['kind']
    return value, result


def region(row):
    """Validate a macroregion identity and labels."""
    object_row(row, ('id', 'nome', 'sigla'))
    return code(row['id'], 1), label(row['nome']), label(row['sigla'])


def uf(row, regions):
    """Validate a UF and its independently listed macroregion parent."""
    object_row(row, ('id', 'nome', 'sigla', 'regiao'))
    identity, name, abbreviation = code(row['id'], 2), label(row['nome']), label(row['sigla'])
    parent = region(row['regiao'])
    if parent[0] not in regions or parent != region(regions[parent[0]]):
        raise ValueError('Unknown or inconsistent UF macroregion')
    if not re.fullmatch('[A-Z]{2}', abbreviation):
        raise ValueError('Invalid UF abbreviation')
    return identity, name, abbreviation, parent[0]


def flat_members(rows, states, regions):
    """Validate the independent flattened membership response."""
    result = {}
    for identity, row in indexed(rows, 'municipio-id', 7).items():
        object_row(row, ('municipio-nome', 'UF-id', 'UF-nome', 'UF-sigla', 'regiao-id', 'regiao-nome', 'regiao-sigla'))
        parent = code(row['UF-id'], 2)
        if parent not in states or identity[:2] != parent:
            raise ValueError('Invalid locality UF parent')
        actual_uf = (parent, label(row['UF-nome']), label(row['UF-sigla']), code(row['regiao-id'], 1))
        if actual_uf != uf(states[parent], regions):
            raise ValueError('Inconsistent flattened UF labels')
        if (actual_uf[3], label(row['regiao-nome']), label(row['regiao-sigla'])) != region(regions[actual_uf[3]]):
            raise ValueError('Inconsistent flattened macroregion')
        result[identity] = (label(row['municipio-nome']), parent)
    return result


def nested_parent(row, parent, states, regions):
    """Check available legacy/modern hierarchies without inventing missing ones."""
    for first, second in (('microrregiao', 'mesorregiao'), ('regiao-imediata', 'regiao-intermediaria')):
        branch = row.get(first)
        if branch is None:
            continue
        object_row(branch, ('id', 'nome', second))
        middle = object_row(branch[second], ('id', 'nome', 'UF'))
        for item in (branch, middle):
            label(item['nome'])
            identity = code(item['id'], 5 if first == 'microrregiao' and item is branch else 6 if item is branch else 4)
            if identity[:2] != parent:
                raise ValueError('Inconsistent analytical-region parent')
        if uf(middle['UF'], regions) != uf(states[parent], regions):
            raise ValueError('Conflicting locality UF hierarchy')


def normalize(snapshot, classification_raw):
    """Return a fully validated national snapshot and stable level-scoped rows."""
    sources, first_date, last_date = documents(snapshot)
    if not {'regioes', 'estados', 'municipios', 'municipios?view=nivelado'}.issubset(sources):
        raise ValueError('Missing national source')
    regions = indexed(sources['regioes'], 'id', 1)
    states = indexed(sources['estados'], 'id', 2)
    localities = indexed(sources['municipios'], 'id', 7)
    expected = {'regioes', 'estados', 'municipios', 'municipios?view=nivelado'} | {f'estados/{identity}/municipios?view=nivelado' for identity in states}
    if set(sources) != expected:
        raise ValueError('Incomplete or unexpected official source set')
    members = flat_members(sources['municipios?view=nivelado'], states, regions)
    if set(members) != set(localities):
        raise ValueError('National municipality responses disagree')
    for identity in states:
        observed = flat_members(sources[f'estados/{identity}/municipios?view=nivelado'], states, regions)
        if observed != {key: value for key, value in members.items() if value[1] == identity}:
            raise ValueError('Incomplete or conflicting per-UF locality membership')
    classification, exceptions = classifications(classification_raw)
    nodes = build_nodes(regions, states, localities, members, exceptions)
    manifest = sorted((item['url'], item['sha256']) for item in snapshot['documents'])
    snapshot_id = digest(canonical({'sources': manifest, 'classification_sha256': digest(classification_raw)}))
    counts = {level: sum(node['level'] == level for node in nodes) for level in ('region', 'uf', 'locality')}
    return {'snapshot_digest': snapshot_id, 'first_retrieved_at': first_date, 'last_retrieved_at': last_date,
            'documents': snapshot['documents'], 'classification': classification, 'counts': counts, 'nodes': nodes}


def build_nodes(regions, states, localities, members, exceptions):
    nodes = []
    for identity, row in regions.items():
        _, name, abbreviation = region(row)
        nodes.append({'geography_id': f'ibge:region:{identity}', 'level': 'region', 'ibge_code': identity,
                      'name': name, 'abbreviation': abbreviation, 'kind': 'region', 'parent_id': None})
    for identity, row in states.items():
        _, name, abbreviation, parent = uf(row, regions)
        nodes.append({'geography_id': f'ibge:uf:{identity}', 'level': 'uf', 'ibge_code': identity,
                      'name': name, 'abbreviation': abbreviation, 'kind': exceptions.get(('uf', identity), 'state'),
                      'parent_id': f'ibge:region:{parent}'})
    for identity, row in localities.items():
        object_row(row, ('nome',))
        name, parent = members[identity]
        if label(row['nome']) != name:
            raise ValueError('National locality labels disagree')
        nested_parent(row, parent, states, regions)
        nodes.append({'geography_id': f'ibge:locality:{identity}', 'level': 'locality', 'ibge_code': identity,
                      'name': name, 'abbreviation': None, 'kind': exceptions.get(('locality', identity), 'municipality'),
                      'parent_id': f'ibge:uf:{parent}'})
    keys = {(node['level'], node['ibge_code']) for node in nodes}
    if not set(exceptions).issubset(keys):
        raise ValueError('Classification refers to an absent source territory')
    if {uf(row, regions)[3] for row in states.values()} != set(regions):
        raise ValueError('Source macroregion has no UFs')
    return nodes
