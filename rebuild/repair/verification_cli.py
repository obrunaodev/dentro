"""Run bounded independent pixel work or inspect current literal-character evidence."""
import argparse
import json
from pathlib import Path

from rebuild.extraction.cli import storage
from rebuild.institutions.sync import connect
from rebuild.repair.verification_store import retry_region
from rebuild.repair.verification_read import decisions,evidence
from rebuild.repair.vision_dispatch import retry,work
from rebuild.repair.vision_gateway import GuardedPixelVisionProvider


def configured_provider(path):
    """Load an owner-only trusted deployment configuration; admission is always explicit."""
    if (not isinstance(path,Path) or path.is_symlink() or not path.is_file()
            or path.stat().st_mode&0o077 or not 0<path.stat().st_size<=65536):
        raise ValueError('Owner-only bounded pixel-worker configuration required')
    value = json.loads(path.read_bytes())
    if type(value) is not dict or set(value)!={'endpoint','pins','admitted','keep_alive_seconds','deadline_seconds'}:
        raise ValueError('Explicit trusted endpoint, pins, admission, retention and deadline required')
    return GuardedPixelVisionProvider(value['endpoint'],value['pins'],admitted=value['admitted'],
        keep_alive_seconds=value['keep_alive_seconds'],deadline_seconds=value['deadline_seconds'])


def main():
    """Expose explicit worker/read/retry actions without accepting client-approved evidence."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('work','read','evidence','retry'))
    parser.add_argument('--intent',help='Exact current deterministic gap intent for work or retry')
    parser.add_argument('--run')
    parser.add_argument('--page',type=int)
    parser.add_argument('--ocr')
    parser.add_argument('--region',help='Exact current mixed-region decision; omitted for empty-native scan recovery')
    parser.add_argument('--provider-config',type=Path)
    parser.add_argument('--after-word',type=int,default=0)
    parser.add_argument('--after-cursor')
    parser.add_argument('--limit',type=int,default=16)
    parser.add_argument('--decision')
    parser.add_argument('--expected-lifetime',type=int)
    parser.add_argument('--reason')
    args = parser.parse_args()
    exact_retry=args.action=='retry' and args.intent is not None
    if args.action=='work' or exact_retry:
        if args.intent is None or args.provider_config is None or any(item is not None for item in (args.run,args.page,args.ocr,args.region)):
            parser.error('Exact work and retry require --intent and --provider-config')
    elif args.intent is not None or any(item is None for item in (args.run,args.page,args.ocr)):
        parser.error('This action requires --run, --page and --ocr')
    with connect() as connection:
        if args.action=='work':
            result = work(connection,storage(),args.intent,provider=configured_provider(args.provider_config))
        elif exact_retry:
            result = retry(connection,args.intent,provider=configured_provider(args.provider_config),
                           expected_lifetime=args.expected_lifetime,reason=args.reason)
        elif args.action=='retry':
            result = retry_region(connection,args.run,args.page,args.ocr,provider=configured_provider(args.provider_config),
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
