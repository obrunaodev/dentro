"""Reviewed report scope, source policies and finite acquisition-free inputs."""
from pathlib import Path
import re
from rebuild.institutions.source import decode

ROOT = Path(__file__).resolve().parents[2]
REBUILD = ROOT / 'rebuild'


def read_config(path):
    """Decode one bounded, checked-in policy or source-root manifest."""
    if not isinstance(path, Path) or not path.is_file() or not 0 < path.stat().st_size <= 256_000:
        raise ValueError('Expected bounded report configuration')
    return decode(path.read_bytes())


def policy_file(folder, name):
    """Resolve only a named JSON policy inside its configured policy directory."""
    if folder not in ('publishers', 'events') or not isinstance(name, str) or not re.fullmatch(r'[a-z0-9_]+\.json', name):
        raise ValueError('Expected a reviewed policy filename')
    return read_config(REBUILD / folder / name)


def settings():
    """Load pilot selection independently of answer labels and previously generated reports."""
    cohorts = read_config(Path(__file__).with_name('pilot.json'))
    manifest = read_config(ROOT / 'docs/specs/dentro-rebuild/fixtures/a1-pilot-roots.json')
    if not isinstance(cohorts, dict) or not 1 <= len(cohorts) <= 32:
        raise ValueError('Expected finite pilot cohort definitions')
    for cohort in cohorts.values():
        level, jurisdiction, workplaces = (cohort[k] for k in ('government_level', 'jurisdiction', 'workplace_ufs'))
        if level == 'federal':
            valid = jurisdiction is None and workplaces and all(re.fullmatch(r'ibge:uf:[0-9]{2}', k) for k in workplaces)
        elif level in ('state', 'municipal'):
            pattern = r'ibge:uf:[0-9]{2}' if level == 'state' else r'ibge:locality:[0-9]{7}'
            valid = not workplaces and isinstance(jurisdiction, str) and re.fullmatch(pattern, jurisdiction)
        else:
            valid = False
        if not valid:
            raise ValueError('Ownership and workplace selection must be distinct')
        for k in ('directories', 'supplemental_directories', 'root_scopes', 'exact_issue_policies', 'municipal_policies',
                  'event_policies', 'authorization_policies', 'access_receipts'):
            names = cohort[k]
            if not isinstance(names, list) or len(names) > 32 or len(set(names)) != len(names):
                raise ValueError('Expected distinct bounded configured inputs')
    return cohorts, manifest


def denominator(expected, observed):
    """Count only the unresolved remainder of an independently defined finite unit."""
    if type(observed) is not int or observed < 0 or (expected is not None and (type(expected) is not int or expected < observed)):
        raise ValueError('Invalid coverage denominator')
    return {'expected': expected, 'observed': observed, 'unresolved': None if expected is None else expected - observed}
