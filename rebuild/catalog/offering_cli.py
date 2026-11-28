"""Assign or read a typed offering through its scoped proofs as an iaia operator."""

import argparse
import json

from rebuild.institutions.sync import connect
from rebuild.catalog.offering_store import assign_offering, read_offering


def main():
    """Run a proof-qualified offering operation against iaia."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('assign','read'))
    parser.add_argument('--opening-proof',required=True)
    parser.add_argument('--role-proof',required=True)
    parser.add_argument('--regime-proof')
    args = parser.parse_args()
    operation = assign_offering if args.action=='assign' else read_offering
    with connect() as connection:
        result = operation(connection,args.opening_proof,args.role_proof,regime_proof_id=args.regime_proof)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))


if __name__=='__main__':
    main()
