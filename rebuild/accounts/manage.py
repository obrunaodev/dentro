"""Provision rebuild accounts using an operator-supplied password, never defaults."""
import argparse
import getpass

from rebuild.accounts.router import connect
from rebuild.accounts.store import create_account


def main():
    """Create an explicit account through the VPS application credential only."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--login', required=True)
    parser.add_argument('--name', required=True)
    args = parser.parse_args()
    password = getpass.getpass('Senha (mínimo 12 caracteres): ')
    confirmation = getpass.getpass('Confirme a senha: ')
    if password != confirmation:
        parser.error('As senhas diferem')
    with connect() as connection:
        create_account(connection, args.login, password, args.name)
    print('PASS: explicitly provisioned account created')


if __name__ == '__main__':
    main()
