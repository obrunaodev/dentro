"""Load scoped institutional and gazette discovery leads from public authorities."""
import json
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.listings.scope_policy import applicable


CATALOG = Path(__file__).with_name('authority-directory-seeds.json')
PUBLIC_SUFFIXES = ('.gov.br', '.jus.br', '.leg.br', '.mp.br', '.tc.br', '.def.br')


@lru_cache(maxsize=2)
def _index(path, modified):
    if path.stat().st_size > 1_048_576:
        raise ValueError('Official directory seed catalog exceeds size limit')
    catalog = json.loads(path.read_bytes())
    if catalog['version'] != 1 or catalog['authority'] != 'discovery_leads':
        raise ValueError('Unsupported official directory seed catalog')
    by_scope, seen = {}, set()
    for row in catalog['leads']:
        scope, kind, url = (row[k] for k in ('scope', 'kind', 'url'))
        if (not applicable(scope) or scope.startswith('municipal:') or kind not in ('orgao', 'diario')
                or not all(canonical_url(row[k]) == row[k] and urlsplit(row[k]).hostname.endswith(PUBLIC_SUFFIXES)
                           for k in ('url', 'directory_url'))
                or not re.fullmatch('[0-9a-f]{64}', row['directory_sha256'])
                or kind == 'diario' and (row.get('provider') != 'official-edition' or not row.get('edition_issuer'))
                or scope.startswith('state:') and re.search(r'\b(?:da cidade|do municipio|prefeitura)\b', normalized(row['authority']))
                or row.get('access') not in ('source_read', 'directory_reference_only')
                or row['access'] == 'source_read' and not re.fullmatch('[0-9a-f]{64}', row.get('target_sha256', ''))
                or 'directory_acronym' in row and not re.fullmatch('[A-Z][A-Z0-9]{2,8}', row['directory_acronym'])
                or not row['authority'].strip() or (scope, kind, url) in seen):
            raise ValueError('Invalid or duplicate official directory seed')
        seen.add((scope, kind, url))
        by_scope.setdefault((scope, kind), []).append(row)
    return by_scope


def directory_leads(scope, kind, catalog=CATALOG):
    """Return scoped official nominations; a fresh reader independently verifies each route."""
    if kind not in ('orgao', 'diario') or not applicable(scope) or scope.startswith('municipal:'):
        return []
    return [dict(row) for row in _index(catalog, catalog.stat().st_mtime_ns).get((scope, kind), ())]


def issuer_matches(candidate, title):
    """Compare the named institution or an acronym explicitly supplied by its official directory."""
    if not isinstance(candidate, dict) or not isinstance(title, str):
        raise ValueError('Expected a scoped authority and portal title')
    name = normalized(candidate['authority']).replace(' do estado ', ' ')
    heading = normalized(title).replace(' do estado ', ' ')
    # A name such as Mato Grosso is also the prefix of another state name.
    markers = [re.escape(name) + r'(?! d[aeo] (?:sul|norte)\b)']
    if candidate.get('directory_acronym'):
        markers.append(re.escape(normalized(candidate['directory_acronym'])))
    return any(re.search(r'(?<!\w)' + token + r'(?!\w)', heading) for token in markers)


def retired_portal(titles):
    """Detect a publisher's own notice that this is its former institutional website."""
    retired = r'\b(?:acesso (?:ao|a) (?:antig[oa] (?:site|portal)|(?:site|portal) antig[oa])|(?:site|portal) (?:desativado|descontinuado)|(?:site|portal) (?:foi )?migrado para)\b'
    return any(re.search(retired, normalized(title)) for title in titles)
