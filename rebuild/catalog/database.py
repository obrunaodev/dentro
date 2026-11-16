"""Use only the configured authority's bounded PostgreSQL connection."""
import os
from pathlib import Path
import re

import psycopg
from psycopg.conninfo import conninfo_to_dict


def connect(side):
    """Open one role-pinned connection without cross-authority configuration."""
    if side not in ('iaia', 'vps'):
        raise ValueError('Unknown authority')
    settings = conninfo_to_dict(os.environ['DATABASE_DSN'])
    if (set(settings) != {'host', 'port', 'dbname', 'user'}
            or settings['dbname'] != f'dentro_{side}'
            or settings['user'] != f'dentro_{side}_app'
            or settings['port'] != '5432'
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,252}', settings['host'])):
        raise ValueError('Invalid authority database configuration')
    password = Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()
    if not re.fullmatch(r'[a-f0-9]{64}', password):
        raise ValueError('Invalid authority password')
    return psycopg.connect(**settings, password=password, connect_timeout=2,
                          options='-c statement_timeout=3000 -c lock_timeout=2000 -c idle_in_transaction_session_timeout=10000')
