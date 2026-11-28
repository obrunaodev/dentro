"""Assign or read the official opening act of a verified contest as an iaia operator."""

import argparse
import json

from rebuild.institutions.sync import connect
from rebuild.catalog.opening_act_store import assign_opening_act, read_opening_act


def main():
    """Run an act identity operation against the exact reviewed contest opening."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('assign','read'))
    parser.add_argument('--contest-id',required=True)
    parser.add_argument('--opening-proof',required=True)
    parser.add_argument('--issuer-binding',help='Exact reviewed handoff issuer binding for this opening')
    args = parser.parse_args()
    operation = assign_opening_act if args.action=='assign' else read_opening_act
    with connect() as connection:
        result = operation(connection,args.contest_id,args.opening_proof,issuer_binding_id=args.issuer_binding)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))


if __name__ == '__main__':
    main()
