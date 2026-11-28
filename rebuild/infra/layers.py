"""Assign every rebuild and tools module a layer, and list imports that point to a higher layer.

`python -m rebuild.infra.layers --write` rewrites layer_allow.json from today's violations.
test_layers fails on a violation missing from that file and on an entry that no longer occurs,
so the file can only shrink unless someone rewrites it on purpose.
"""
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALLOW = Path(__file__).with_name('layer_allow.json')
# ops is last: it may import anything, and nothing below it may import ops.
ORDER = ['core', 'delivery', 'registry', 'acquisition', 'extraction', 'interpretation', 'product', 'ops']
PACKAGES = {
    'core': 'core', 'delivery': 'delivery',
    'geography': 'registry', 'institutions': 'registry', 'publishers': 'registry', 'inventory': 'registry',
    'blind': 'acquisition', 'evidence': 'acquisition', 'listings': 'acquisition',
    'extraction': 'extraction', 'native': 'extraction', 'repair': 'extraction',
    'events': 'interpretation',
    'catalog': 'product', 'accounts': 'product',
    'infra': 'ops', 'migrations': 'ops', 'storage': 'ops', 'automation': 'ops',
}
# Modules whose layer differs from their package's, from the audit in refactor-plan.md section 3.
# catalog/wire, auth, delivery_outbox and accounts/private_{transport,delivery} stay product:
# step 2.2 found they hold catalog and account logic (phase2-foundations.md).
MODULES = {
    'rebuild.listings.scope_policy': 'registry', 'rebuild.listings.source_discovery_worker': 'registry',
    'rebuild.listings.source_url_registry': 'registry', 'rebuild.listings.national_source_leads': 'registry',
    'rebuild.events.transport': 'acquisition',
    # The production S3 client: the evidence archive and private uploads call it.
    'rebuild.storage.sigv4': 'acquisition',
    **{f'rebuild.listings.dossier_{name}': 'extraction' for name in (
        'extraction_page', 'extraction_regions', 'extraction_store', 'extraction_vision',
        'table_cells', 'table_layout', 'table_rows')},
    **{f'rebuild.catalog.{name}': 'interpretation' for name in (
        'act_assembly', 'act_scope_policy', 'identity', 'role_matching', 'edition_opening_policy')},
    'rebuild.listings.dossier_queue': 'interpretation',
}


def modules():
    """Module name -> file, for every .py file under rebuild/ and tools/."""
    found = {}
    for base in ('rebuild', 'tools'):
        for path in sorted((ROOT / base).rglob('*.py')):
            parts = path.relative_to(ROOT).with_suffix('').parts
            if '__pycache__' not in parts:
                found['.'.join(parts[:-1] if parts[-1] == '__init__' else parts)] = path
    return found


def layer(module):
    parts = module.split('.')
    if parts[0] == 'tools' or parts[-1] in ('run', 'verify') or parts[-1].startswith(('test_', 'verify_')):
        return 'ops'
    return MODULES.get(module) or PACKAGES[parts[1]]


def _imports(path, known):
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names if alias.name in known)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            # `from rebuild.catalog import wire` names modules; `from rebuild.catalog.wire import check` does not.
            submodules = [f'{node.module}.{alias.name}' for alias in node.names]
            submodules = [name for name in submodules if name in known]
            yield from submodules or ([node.module] if node.module in known else [])


def violations():
    known = modules()
    found = set()
    for module, path in known.items():
        for target in _imports(path, known):
            if ORDER.index(layer(target)) > ORDER.index(layer(module)):
                found.add((module, target))
    return sorted(found)


if __name__ == '__main__':
    if sys.argv[1:] != ['--write']:
        raise SystemExit('usage: python -m rebuild.infra.layers --write')
    ALLOW.write_text('[\n' + ',\n'.join(json.dumps(list(pair)) for pair in violations()) + '\n]\n')
    print('wrote', ALLOW)
