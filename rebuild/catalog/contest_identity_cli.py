"""Assign or read a contest ID from a current reviewed opening proof as an iaia operator."""

import argparse
import json

from rebuild.institutions.sync import connect
from rebuild.catalog.contest_identity_store import assign_contest_identity, read_contest_identity


def main():
    """Run a proof-qualified contest identity operation against iaia."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('assign','read'))
    parser.add_argument('--proof',required=True)
    parser.add_argument('--issuer-binding',help='Exact reviewed handoff issuer binding for this opening')
    args = parser.parse_args()
    operation = assign_contest_identity if args.action=='assign' else read_contest_identity
    with connect() as connection:
        result = operation(connection,args.proof,issuer_binding_id=args.issuer_binding)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))


if __name__ == '__main__':
    main()
