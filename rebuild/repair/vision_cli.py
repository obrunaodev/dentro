"""Assess deterministic literal gaps and persist non-dispatching pixel request metadata."""
import argparse
import json
from pathlib import Path

from rebuild.institutions.sync import connect
from rebuild.repair.verification_cli import configured_provider
from rebuild.repair.vision_store import assess_gap,read_assessment,request_pixel,read_pixel,pending_pixels


def _gap(path):
    if not isinstance(path,Path) or path.is_symlink() or not path.is_file() or not 0<path.stat().st_size<=4096:
        raise ValueError('Bounded reference-only gap file required')
    return json.loads(path.read_bytes())


def main():
    """Expose metadata-only readiness/discovery/resume; every result withholds model dispatch permission."""
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('assess','assessment','request','pending','read','resume'))
    parser.add_argument('--run')
    parser.add_argument('--page',type=int)
    parser.add_argument('--gap',type=Path)
    parser.add_argument('--assessment')
    parser.add_argument('--provider-config',type=Path)
    parser.add_argument('--intent')
    parser.add_argument('--profile')
    parser.add_argument('--after',default='0'*64)
    parser.add_argument('--limit',type=int,default=20)
    args=parser.parse_args()
    with connect() as connection:
        if args.action=='assess':
            result=assess_gap(connection,args.run,args.page,_gap(args.gap))
        elif args.action=='assessment':
            result=read_assessment(connection,args.assessment)
        elif args.action=='request':
            result=request_pixel(connection,args.assessment,provider=configured_provider(args.provider_config))
        elif args.action=='pending':
            result=pending_pixels(connection,args.run,args.profile,after=args.after,limit=args.limit)
        else:
            result=read_pixel(connection,args.intent)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))


if __name__=='__main__':
    main()
