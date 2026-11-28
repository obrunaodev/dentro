"""Operate material-gap review cases from the trusted iaia command line."""

import argparse
import json
from pathlib import Path

from rebuild.institutions.source import decode
from rebuild.institutions.sync import connect
from rebuild.repair.vision_review import case_history, open_case, read_case, review_case


def _file(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Bounded review reference file required')
    with path.open('rb') as file:
        raw = file.read(8193)
    if len(raw) > 8192:
        raise ValueError('Review reference file exceeds byte budget')
    return decode(raw)


def _audit(parser):
    parser.add_argument('--actor', required=True)
    parser.add_argument('--reason', required=True)
    parser.add_argument('--assessment', required=True)
    parser.add_argument('--intent')
    parser.add_argument('--lease-token')


def main():
    """Open, decide, inspect or page through backend-only material-gap reviews."""
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='command', required=True)
    opening = actions.add_parser('open')
    _audit(opening)
    opening.add_argument('--claims', type=Path, required=True)
    review = actions.add_parser('review')
    _audit(review)
    review.add_argument('--case', required=True)
    review.add_argument('--expected-revision', type=int, required=True)
    review.add_argument('--action', choices=('reject', 'reopen', 'resolve'), required=True)
    review.add_argument('--correction', type=Path)
    actions.add_parser('read').add_argument('--case', required=True)
    history = actions.add_parser('history')
    history.add_argument('--case', required=True)
    history.add_argument('--after', type=int, default=0)
    history.add_argument('--limit', type=int, default=16)
    args = parser.parse_args()
    with connect() as connection:
        if args.command == 'open':
            result = open_case(connection, args.assessment, _file(args.claims), args.actor, args.reason,
                               intent_id=args.intent, lease_token=args.lease_token)
        elif args.command == 'review':
            correction = None if args.correction is None else _file(args.correction)
            result = review_case(connection, args.case, args.expected_revision, args.action, args.assessment,
                                 args.actor, args.reason, intent_id=args.intent, lease_token=args.lease_token,
                                 correction=correction)
        elif args.command == 'read':
            result = read_case(connection, args.case)
        else:
            result = case_history(connection, args.case, after=args.after, limit=args.limit)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))


if __name__ == '__main__':
    main()
