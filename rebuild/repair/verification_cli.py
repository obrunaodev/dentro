"""Run bounded independent pixel work or inspect current literal-character evidence."""
import argparse
import json
from pathlib import Path

from rebuild.extraction.cli import storage
from rebuild.listings.runner import connect
from .verification_store import verify_page,retry_region
from .verification_read import decisions,evidence


def configured_provider(path):
    """Load an owner-only trusted deployment configuration; admission is always explicit."""
    if (not isinstance(path,Path) or path.is_symlink() or not path.is_file()
            or path.stat().st_mode&0o077 or not 0<path.stat().st_size<=65536):
        raise ValueError('Owner-only bounded pixel-worker configuration required')
    value = json.loads(path.read_bytes())
    if type(value) is not dict or set(value)!={'endpoint','pins','admitted','keep_alive_seconds','deadline_seconds'}:
        raise ValueError('Explicit trusted endpoint, pins, admission, retention and deadline required')
    from rebuild.native.pixel_vision import PixelVisionProvider
    return PixelVisionProvider(value['endpoint'],value['pins'],admitted=value['admitted'],
        keep_alive_seconds=value['keep_alive_seconds'],deadline_seconds=value['deadline_seconds'])


def main():
    """Expose explicit worker/read/retry actions without accepting client-approved evidence."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('work','read','evidence','retry'))
    parser.add_argument('--run',required=True)
    parser.add_argument('--page',required=True,type=int)
    parser.add_argument('--ocr',required=True)
    parser.add_argument('--region',help='Exact current mixed-region decision; omitted for empty-native scan recovery')
    parser.add_argument('--provider-config',type=Path)
    parser.add_argument('--after-word',type=int,default=0)
    parser.add_argument('--max-regions',type=int,default=4)
    parser.add_argument('--after-cursor')
    parser.add_argument('--limit',type=int,default=16)
    parser.add_argument('--decision')
    parser.add_argument('--expected-lifetime',type=int)
    parser.add_argument('--reason')
    args = parser.parse_args()
    with connect() as connection:
        if args.action in ('work','retry'):
            provider = configured_provider(args.provider_config)
            if args.action=='work':
                result = verify_page(connection,storage(),args.run,args.page,args.ocr,provider=provider,
                                     after_word=args.after_word,max_regions=args.max_regions,region_decision_id=args.region)
            else:
                result = retry_region(connection,args.run,args.page,args.ocr,provider=provider,
                    after_word=args.after_word,expected_lifetime=args.expected_lifetime,reason=args.reason,region_decision_id=args.region)
        elif args.action=='evidence':
            result = evidence(connection,args.run,args.page,args.ocr,args.decision,region_decision_id=args.region)
        else:
            if args.after_cursor is not None and len(args.after_cursor)>256:
                raise ValueError('Bounded composite cursor required')
            cursor = tuple(json.loads(args.after_cursor)) if args.after_cursor is not None else None
            result = decisions(connection,args.run,args.page,args.ocr,after=cursor,limit=args.limit,region_decision_id=args.region)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))


if __name__=='__main__':
    main()
