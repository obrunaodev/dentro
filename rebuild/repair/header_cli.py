"""Inspect adjacent-page literal correspondence or attach a distinct reviewed split-boundary attestation."""
import argparse
import json
import os
from pathlib import Path

from rebuild.extraction.cli import storage
from rebuild.institutions.sync import connect
from rebuild.repair.header_store import qualify_headers,read_header,review_boundary,revoke_boundary
from rebuild.repair.native_copy_cli import _review


def main():
    """Expose bounded backend header work/read and trusted one-way review controls."""
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('work','read','review','revoke'))
    parser.add_argument('--run')
    parser.add_argument('--left-page',type=int)
    parser.add_argument('--left-table',type=int,default=0)
    parser.add_argument('--right-table',type=int,default=0)
    parser.add_argument('--fragments',type=int,nargs=2)
    parser.add_argument('--header')
    parser.add_argument('--review',type=Path)
    parser.add_argument('--reason')
    args=parser.parse_args()
    with connect() as connection:
        if args.action=='work':
            path=Path(os.environ['LAYOUT_MODELS_MANIFEST'])
            if not 0<path.stat().st_size<=65536:
                parser.error('Bounded offline manifest required')
            result=qualify_headers(connection,storage(),args.run,args.left_page,
                models_root=Path(os.environ['LAYOUT_MODELS_ROOT']),models_manifest=json.loads(path.read_bytes()),
                left_table=args.left_table,right_table=args.right_table,
                mode='split_fragment' if args.fragments is not None else 'repeat',fragment_cells=args.fragments)
        elif args.action=='read':
            result=read_header(connection,args.run,args.header)
        elif args.action=='review':
            result=review_boundary(connection,args.run,args.header,_review(args.review))
        else:
            result=revoke_boundary(connection,args.header,args.reason)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))


if __name__=='__main__':
    main()
