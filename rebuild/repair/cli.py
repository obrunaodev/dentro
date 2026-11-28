"""Qualify one explicitly selected native page against an offline layout candidate."""
import argparse
import json
import os
from pathlib import Path

from rebuild.extraction.cli import storage
from rebuild.institutions.sync import connect
from rebuild.repair.store import qualify


def main():
    """Return bounded qualification summary; cell proof remains persisted for inspection."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',required=True)
    parser.add_argument('--page',type=int,required=True)
    args = parser.parse_args()
    manifest = Path(os.environ['LAYOUT_MODELS_MANIFEST'])
    if not 0<manifest.stat().st_size<=65536:
        parser.error('Bounded offline model manifest required')
    with connect() as connection:
        result = qualify(connection,storage(),args.run,args.page,models_root=Path(os.environ['LAYOUT_MODELS_ROOT']),
                         models_manifest=json.loads(manifest.read_bytes()))
    if 'proof' in result:
        proof = result.pop('proof')
        result['summary'] = {'cells':len(proof['cells']),'supported_cells':sum(cell['state']=='native_supported' for cell in proof['cells']),
                             'pending_cells':len(proof['pending_cell_refs']),'associations':len(proof['associations']),
                             'pending_cell_ranges':len(proof['pending_cell_ranges']),
                             'fact_approval':False}
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))


if __name__=='__main__':
    main()
