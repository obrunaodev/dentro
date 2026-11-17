"""Enroll, process or inspect bounded persisted native page work without side effects on reads."""
import argparse
import json
import os
from pathlib import Path

from rebuild.evidence.storage import PublicStorage
from rebuild.listings.runner import connect
from .queue import enroll, retry_exhausted
from .read import assemble
from .worker import work_one


def storage():
    """Load only explicit operator public-storage configuration and its single credential."""
    return PublicStorage(Path(os.environ['S3_PUBLIC_CREDENTIAL_FILE']),
                         endpoint=os.environ['S3_PUBLIC_ENDPOINT'],bucket=os.environ['S3_PUBLIC_BUCKET'])


def main():
    """Run one finite native command; the read command only assembles saved checkpoints."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('enroll','work','read','retry-exhausted'))
    for name in ('source','listing','publication','item-digest','content-digest','run','reason'):
        parser.add_argument('--'+name)
    parser.add_argument('--max-pages',type=int,default=10)
    parser.add_argument('--page',type=int)
    args = parser.parse_args()
    if not 1<=args.max_pages<=100:
        parser.error('At most 100 native pages per command')
    with connect() as connection:
        if args.action=='enroll':
            result = enroll(connection,storage(),args.source,args.listing,args.publication,args.item_digest,args.content_digest)
        elif args.action=='read':
            result = assemble(connection,args.run)
        elif args.action=='retry-exhausted':
            result = {'re_enrolled_pages':retry_exhausted(connection,args.run,args.reason)}
        else:
            results,client = [],storage()
            for _ in range(args.max_pages):
                result = work_one(connection,client,args.run,page=args.page)
                results.append(result)
                if result['status']=='idle' or args.page is not None:
                    break
            result = {'run_id':args.run,'results':results}
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))


if __name__=='__main__':
    main()
