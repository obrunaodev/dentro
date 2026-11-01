"""Locate unreadable PostgreSQL text rows without changing the source database."""
import argparse
import json
import os
from pathlib import Path

import psycopg
from psycopg import sql


def unreadable_ranges(connection, table, column, key='id', lower=None, upper=None):
    """Bisect failed text reads, reporting only damaged primary keys and SQLSTATEs."""
    if any(not isinstance(value, str) or not value.isidentifier() for value in (table, column, key)):
        raise ValueError('Invalid integrity scan identifiers')
    if (lower is None) != (upper is None) or lower is not None and (type(lower) is not int or type(upper) is not int or lower > upper):
        raise ValueError('Invalid integrity scan range')
    if lower is None:
        row = connection.execute(sql.SQL('SELECT min({k}),max({k}) FROM {t}').format(
            k=sql.Identifier(key), t=sql.Identifier(table))).fetchone()
        if row[0] is None:
            return []
        lower, upper = row
    failures = []
    pending = [(lower, upper)]
    while pending:
        start, end = pending.pop()
        try:
            with connection.transaction():
                connection.execute(sql.SQL('SELECT count(md5({c})) FROM {t} WHERE {k} BETWEEN %s AND %s').format(
                    c=sql.Identifier(column), t=sql.Identifier(table), k=sql.Identifier(key)), (start, end)).fetchone()
        except psycopg.errors.DataCorrupted as error:
            if start == end:
                failures.append({'table': table, 'column': column, 'key': key, 'id': start, 'sqlstate': error.sqlstate})
            else:
                middle = (start + end) // 2
                pending.extend([(middle + 1, end), (start, middle)])
    return failures


def main():
    """Write a private diagnostic receipt; no repair or mutation is performed."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--table', required=True)
    parser.add_argument('--column', required=True)
    parser.add_argument('--receipt', required=True)
    args = parser.parse_args()
    with psycopg.connect(os.environ['DATABASE_URL'], autocommit=True) as connection:
        failures = unreadable_ranges(connection, args.table, args.column)
    with Path(args.receipt).open('x') as stream:
        os.chmod(args.receipt, 0o600)
        json.dump({'failures': failures}, stream)
    print(json.dumps({'unreadable_rows': len(failures), 'failures': failures}))


if __name__ == '__main__':
    main()
