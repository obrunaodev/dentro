"""Assign or read a contest ID from a current reviewed opening proof as an iaia operator."""

import argparse
import json

from rebuild.listings.runner import connect
from .contest_identity_store import assign_contest_identity, read_contest_identity


def main():
    """Run a proof-qualified contest identity operation against iaia."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('assign','read'))
    parser.add_argument('--proof',required=True)
    args = parser.parse_args()
    operation = assign_contest_identity if args.action=='assign' else read_contest_identity
    with connect() as connection:
        result = operation(connection,args.proof)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))


if __name__ == '__main__':
    main()
