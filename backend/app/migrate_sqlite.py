"""Copy a development SQLite database into an empty PostgreSQL database."""
import argparse
import os
import sqlite3
from pathlib import Path

TABLES = {
    'users': ('id', 'username', 'password_hash', 'role', 'profile_text'),
    'sessions': ('digest', 'user_id', 'expires_at'),
    'user_region_preferences': ('user_id', 'payload', 'updated_at'),
    'user_collection_sources': ('user_id', 'payload', 'updated_at'),
    'collection_refresh_requests': ('user_id', 'source_id', 'requested_at', 'completed_at'),
    'opportunities': ('id', 'payload', 'category'),
    'opportunity_versions': ('id', 'opportunity_id', 'payload', 'category', 'recorded_at'),
    'saved': ('user_id', 'opportunity_id'),
    'source_offsets': ('source_id', 'next_offset', 'generation', 'search_cursor'),
    'source_runs': ('id', 'source_id', 'status', 'checked_at', 'result'),
    'source_observations': ('id', 'run_id', 'payload'),
    'opportunity_evidence': ('opportunity_id', 'observation_id', 'relationship', 'notice_id', 'notice_url', 'notice_sha256', 'institution', 'document_kind', 'notice_text_sha256'),
    'opportunity_aliases': ('alias_id', 'canonical_id', 'proof', 'created_at'),
    'source_document_versions': ('source_id', 'url', 'sha256', 'run_id'),
    'source_document_changes': ('id', 'source_id', 'run_id', 'url', 'change', 'previous_sha256', 'sha256'),
    'source_document_retries': ('source_id', 'url', 'attempts', 'next_retry_at', 'last_failed_at', 'last_error', 'run_id'),
    'source_linked_offsets': ('source_id', 'parent_url', 'next_offset', 'discovery_cursor', 'updated_run_id'),
    'documents': ('id', 'user_id', 'title', 'path', 'pages', 'extraction_status'),
}


def migrate(source_path, database_url, source_root, target_root):
    """Copy records atomically; document files must be copied separately."""
    import psycopg
    from .postgres import PostgresRepository
    source_path = Path(source_path).resolve(strict=True)
    source_root = Path(source_root).resolve(strict=True)
    target_root = Path(target_root)
    if not target_root.is_absolute():
        raise ValueError('Target document root must be absolute')
    PostgresRepository(database_url)
    uri = source_path.as_uri() + '?mode=ro'
    with sqlite3.connect(uri, uri=True) as source, psycopg.connect(database_url) as target:
        target.execute('LOCK TABLE ' + ', '.join(TABLES) + ' IN ACCESS EXCLUSIVE MODE')
        if any(target.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone() for table in TABLES):
            raise ValueError('Target database must be empty; nothing was copied')
        source.execute('BEGIN')
        existing = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'source_observations' in existing:
            storage_columns = {row[1] for row in source.execute('PRAGMA table_info(source_observations)')}
            if ('payload_storage_version' in storage_columns and
                    source.execute('SELECT 1 FROM source_observations WHERE payload_storage_version IS NULL OR payload_storage_version<>1 LIMIT 1').fetchone()):
                raise ValueError('Referenced observation storage requires a storage-aware transfer; nothing was copied')
        counts = {}
        for table, columns in TABLES.items():
            if table not in existing:
                counts[table] = 0
                continue
            select_columns = list(columns)
            if table == 'source_offsets':
                existing_columns = {row[1] for row in source.execute('PRAGMA table_info(source_offsets)')}
                if 'generation' not in existing_columns:
                    select_columns[2] = '0'
                if 'search_cursor' not in existing_columns:
                    select_columns[3] = 'NULL'
            if table == 'source_linked_offsets':
                existing_columns = {row[1] for row in source.execute('PRAGMA table_info(source_linked_offsets)')}
                if 'discovery_cursor' not in existing_columns:
                    select_columns[3] = 'NULL'
                if 'updated_run_id' not in existing_columns:
                    select_columns[4] = 'NULL'
            if table == 'source_observations':
                select_columns[0] = 'rowid'
            if table == 'opportunity_evidence':
                existing_columns = {row[1] for row in source.execute('PRAGMA table_info(opportunity_evidence)')}
                if 'notice_text_sha256' not in existing_columns:
                    select_columns[8] = 'NULL'
            rows = source.execute(f"SELECT {','.join(select_columns)} FROM {table}").fetchall()
            if table == 'documents':
                rewritten = []
                for row in rows:
                    values = list(row)
                    path = Path(values[3]).resolve(strict=False)
                    try:
                        relative = path.relative_to(source_root)
                    except ValueError as exc:
                        raise ValueError(f'Document path outside source root: {path}') from exc
                    values[3] = str(target_root / relative)
                    rewritten.append(values)
                rows = rewritten
            sql = f"INSERT INTO {table} ({','.join(columns)}) VALUES ({','.join(['%s'] * len(columns))})"
            with target.cursor() as cursor:
                cursor.executemany(sql, rows)
            counts[table] = len(rows)
        for table in ('users', 'source_runs', 'source_observations', 'source_document_changes', 'opportunity_versions'):
            target.execute(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) FROM {table}")
        return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sqlite', required=True)
    parser.add_argument('--database-url', default=os.environ.get('DATABASE_URL'))
    parser.add_argument('--source-root', required=True)
    parser.add_argument('--target-root', required=True)
    args = parser.parse_args()
    if not args.database_url:
        parser.error('Set DATABASE_URL or pass --database-url')
    print(migrate(args.sqlite, args.database_url, args.source_root, args.target_root))


if __name__ == '__main__':
    main()
