"""Bounded PostgreSQL readiness for the isolated rebuild shell."""
import os
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from psycopg.conninfo import conninfo_to_dict


def database_settings():
    dsn = os.environ.get('DATABASE_DSN')
    password_file = os.environ.get('DATABASE_PASSWORD_FILE')
    if not dsn or not password_file:
        raise RuntimeError('PostgreSQL configuration is required')
    try:
        settings = conninfo_to_dict(dsn)
        password = Path(password_file).read_text().strip()
    except (OSError, psycopg.Error, ValueError):
        raise RuntimeError('Invalid PostgreSQL configuration') from None
    if (settings.get('dbname') != 'dentro_vps'
            or settings.get('user') != 'dentro_vps_app'
            or not settings.get('host') or not password
            or set(settings) != {'host', 'port', 'dbname', 'user'}
            or settings['port'] != '5432'
            or not all(c.isalnum() or c in '.-' for c in settings['host'])):
        raise RuntimeError('Invalid PostgreSQL application identity')
    return settings, password


# Validate configuration before accepting requests; never fall back to SQLite.
SETTINGS, PASSWORD = database_settings()
@asynccontextmanager
async def lifespan(application):
    if isinstance(health(), JSONResponse):
        raise RuntimeError('PostgreSQL is unavailable')
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.get('/api/health')
def health():
    """Check the configured app role against its PostgreSQL database."""
    try:
        with psycopg.connect(**SETTINGS, password=PASSWORD, connect_timeout=2,
                             options='-c statement_timeout=1500',
                             application_name='dentro-rebuild-b12') as connection:
            with connection.cursor() as cursor:
                cursor.execute('SELECT current_database(), current_user, 1')
                database, role, probe = cursor.fetchone()
        if (database, role, probe) != ('dentro_vps', 'dentro_vps_app', 1):
            return JSONResponse({'status': 'unavailable', 'database': 'unavailable'}, status_code=503)
    except psycopg.Error:
        return JSONResponse({'status': 'unavailable', 'database': 'unavailable'}, status_code=503)
    return {'status': 'ready', 'database': 'postgresql'}
