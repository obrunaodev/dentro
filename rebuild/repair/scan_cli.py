"""Recover or inspect explicitly selected empty-native scan observations."""
import argparse
import json

from rebuild.extraction.cli import storage
from rebuild.institutions.sync import connect
from rebuild.repair.scan import recover
from rebuild.repair.scan_read import words


def main():
    """Run bounded scan recovery or a read-only pending-word inspection; never verify facts."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('recover','read'))
    parser.add_argument('--run',required=True)
    parser.add_argument('--page',type=int,required=True)
    parser.add_argument('--crop',nargs=4,type=float)
    parser.add_argument('--candidate')
    parser.add_argument('--after-word',type=int,default=0)
    parser.add_argument('--limit',type=int,default=200)
    args = parser.parse_args()
    with connect() as connection:
        if args.action=='read':
            result = words(connection,args.run,args.page,args.candidate,after_word=args.after_word,limit=args.limit)
        else:
            result = recover(connection,storage(),args.run,args.page,crop=tuple(args.crop) if args.crop is not None else None)
            if 'decision' in result:
                decision = result.pop('decision')
                result['summary'] = {'pending_word_ranges':decision['pending_word_ranges'],
                                     'numeric_words':len(decision['numeric_word_orders']),
                                     'ordinal_words':len(decision['ordinal_word_orders']),
                                     'next_step':decision['next_step'],'literal_verified':False,'fact_approval':False}
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))


if __name__=='__main__':
    main()
