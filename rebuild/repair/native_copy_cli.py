"""Qualify an internally reviewed act counterpart or inspect its current native literal evidence."""
import argparse
import json
from pathlib import Path

from rebuild.institutions.sync import connect
from rebuild.repair.native_copy_store import qualify,apply_copy,preferred,revoke_qualification


def _review(path):
    if (not isinstance(path,Path) or path.is_symlink() or not path.is_file()
            or path.stat().st_mode&0o077 or not 0<path.stat().st_size<=32768):
        raise ValueError('Owner-only reviewed source-scope evidence file required')
    return json.loads(path.read_bytes())


def main():
    """Expose reviewed qualification, bounded work/read and irreversible withdrawal, never accepted JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('qualify','work','preferred','revoke'))
    parser.add_argument('--scan-run')
    parser.add_argument('--scan-page',type=int,default=1)
    parser.add_argument('--ocr')
    parser.add_argument('--copy-run')
    parser.add_argument('--copy-page',type=int,default=1)
    parser.add_argument('--review',type=Path)
    parser.add_argument('--qualification')
    parser.add_argument('--after-word',type=int,default=0)
    parser.add_argument('--max-regions',type=int,default=4)
    parser.add_argument('--after-member',type=int,default=0)
    parser.add_argument('--limit',type=int,default=32)
    parser.add_argument('--reason')
    args = parser.parse_args()
    with connect() as connection:
        if args.action=='qualify':
            result=qualify(connection,args.scan_run,args.scan_page,args.ocr,args.copy_run,args.copy_page,_review(args.review))
        elif args.action=='work':
            result=apply_copy(connection,args.qualification,after_word=args.after_word,max_regions=args.max_regions)
        elif args.action=='preferred':
            result=preferred(connection,args.qualification,after_member=args.after_member,limit=args.limit)
        else:
            result=revoke_qualification(connection,args.qualification,args.reason)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))


if __name__=='__main__':
    main()
