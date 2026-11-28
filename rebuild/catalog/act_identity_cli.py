"""Assign or read an act ID from a current reviewed scope proof as an iaia operator."""

import argparse
import json

from rebuild.institutions.sync import connect
from rebuild.catalog.act_identity_store import assign_act_identity, read_act_identity


def main():
    """Use the application's trusted database authority without accepting supplied identity fields."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('assign','read'))
    parser.add_argument('--proof',required=True)
    args = parser.parse_args()
    operation = assign_act_identity if args.action=='assign' else read_act_identity
    with connect() as connection:
        result = operation(connection,args.proof)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))


if __name__=='__main__':
    main()
