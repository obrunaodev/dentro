"""Apply the same territory rules to discovery demand and registry observations."""

from functools import lru_cache
from pathlib import Path
import json
import re


_SCOPE = re.compile(r'(federal|state|municipal):(executive|legislative|judiciary|independent):'
                    r'(-|[0-9]{2}):(-|[0-9]{7})')


@lru_cache(maxsize=1)
def _special_localities():
    policy = json.loads((Path(__file__).parents[1] / 'geography' / 'classifications.json').read_bytes())
    return {row['ibge_code'] for row in policy['exceptions'] if row['level'] == 'locality'}


def applicable(scope):
    """Check whether this public discovery key can denote a government scope."""
    if not isinstance(scope, str) or (match := _SCOPE.fullmatch(scope)) is None:
        return False
    level, power, uf, city = match.groups()
    if level == 'federal':
        return (uf, city) == ('-', '-')
    if level == 'state':
        return uf != '-' and city == '-'
    return (uf != '-' and city.startswith(uf) and city not in _special_localities()
            and power in ('executive', 'legislative'))
