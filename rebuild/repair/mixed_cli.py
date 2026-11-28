"""Recover one explicit unresolved mixed-page crop or read its durable pending observations."""
import argparse
import json
from rebuild.extraction.cli import storage
from rebuild.institutions.sync import connect
from rebuild.repair.mixed import recover_region,pending_regions,resume_region
from rebuild.repair.mixed_read import read_region


def main():
    """Expose bounded CPU work and current evidence reads without page or fact approval."""
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('work','read','pending','resume'))
    parser.add_argument('--run')
    parser.add_argument('--page',type=int)
    parser.add_argument('--kind',choices=('image','uncovered'))
    parser.add_argument('--crop',type=float,nargs=4)
    parser.add_argument('--placement',type=int)
    parser.add_argument('--region')
    parser.add_argument('--after',type=int,default=0)
    parser.add_argument('--limit',type=int,default=20)
    parser.add_argument('--held-tokens',action='store_true')
    parser.add_argument('--after-intent',default='0'*64)
    args=parser.parse_args()
    with connect() as connection:
        if args.action=='pending':
            result=pending_regions(connection,args.run,after=args.after_intent,limit=args.limit)
        elif args.action=='resume':
            result=resume_region(connection,storage(),args.region)
        elif args.action=='work':
            result=recover_region(connection,storage(),args.run,args.page,args.kind,tuple(args.crop) if args.crop is not None else None,placement=args.placement)
        else:
            result=read_region(connection,args.run,args.page,args.region,after=args.after,limit=args.limit,held_tokens=args.held_tokens)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))


if __name__=='__main__':
    main()
