"""Register, read or withdraw reviewed native act scope as a trusted iaia operator."""
import argparse
import json
from pathlib import Path

from rebuild.institutions.source import decode
from rebuild.institutions.sync import connect
from rebuild.catalog.act_scope import read_scope, register_scope, withdraw_scope


def _references(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('A bounded regular file of review locators is required')
    with path.open('rb') as stream:
        raw = stream.read(32769)
    if len(raw) > 32768:
        raise ValueError('Review locators exceed the byte budget')
    return decode(raw)


def main():
    """Expose review writes and reads through the trusted application database authority."""
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action',required=True)
    register = actions.add_parser('register')
    register.add_argument('--run',required=True)
    register.add_argument('--origin',required=True)
    register.add_argument('--locators',required=True,type=Path)
    read = actions.add_parser('read')
    read.add_argument('--proof',required=True)
    withdraw = actions.add_parser('withdraw')
    withdraw.add_argument('--proof',required=True)
    for command in (register,withdraw):
        command.add_argument('--reviewer',required=True)
        command.add_argument('--reason',required=True)
    args = parser.parse_args()
    with connect() as connection:
        if args.action=='register':
            result = register_scope(connection,args.run,args.origin,_references(args.locators),args.reviewer,args.reason)
        elif args.action=='read':
            result = read_scope(connection,args.proof)
        else:
            result = withdraw_scope(connection,args.proof,args.reviewer,args.reason)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))


if __name__=='__main__':
    main()
