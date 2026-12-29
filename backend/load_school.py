"""Copy the school records and its IAM tables from PostgreSQL to ClickHouse. PostgreSQL is only read.

Stop the chat first, then start it again. A running chat refuses to answer once its permissions change under it.
"""
import os
import sys
from contextlib import closing

import psycopg2

from backend import school_permissions
from backend.analytics_engine import engine
from backend.config import require_postgres_url
from backend.permission_source import COLUMNS, source_database
from backend.sync_worker import run_one_way_sync

# Anything else, such as JSON, stays text.
TYPES = {'boolean': 'Bool', 'uuid': 'UUID', 'smallint': 'Int64', 'integer': 'Int64', 'bigint': 'Int64',
         'date': 'Date32', 'timestamp with time zone': "DateTime64(6, 'UTC')", 'timestamp without time zone': 'DateTime64(6)'}


def copy_permissions(owner, db):
    """Copy only the fields that decide access, then swap the whole database in at once."""
    staging, old = db + '_new', db + '_old'
    for name in (staging, old):
        owner.command(f'DROP DATABASE IF EXISTS {name} SYNC')
    owner.command(f'CREATE DATABASE {staging}')
    with closing(psycopg2.connect(require_postgres_url(), connect_timeout=10,
                                  options='-c statement_timeout=30000')) as source:
        source.set_session(readonly=True, isolation_level='REPEATABLE READ')
        with source.cursor() as cur:
            for table, names in COLUMNS.items():
                names = names.split(', ')
                cur.execute("""SELECT column_name, data_type FROM information_schema.columns
                               WHERE table_schema = 'public' AND table_name = %s""", (table,))
                types = dict(cur.fetchall())
                fields = ', '.join(f"{n} Nullable({TYPES.get(types[n], 'String')})" for n in names)
                owner.command(f'CREATE TABLE {staging}.{table} ({fields}) ENGINE = MergeTree ORDER BY tuple()')
                cur.execute(f"SELECT {', '.join(names)} FROM public.{table} ORDER BY id")
                rows = cur.fetchall()
                if rows:
                    owner.insert(f'{staging}.{table}', rows, column_names=names)
    if int(owner.command('SELECT count() FROM system.databases WHERE name = {db:String}', parameters={'db': db})):
        owner.command(f'RENAME DATABASE {db} TO {old}')
    owner.command(f'RENAME DATABASE {staging} TO {db}')
    owner.command(f'DROP DATABASE IF EXISTS {old} SYNC')


def main():
    db = source_database()
    if db is None:
        raise SystemExit('Đặt MCP_PERMISSION_SOURCE=clickhouse.')
    run_one_way_sync(engine)
    copy_permissions(engine._get_client('owner'), db)
    # The project's own check: verify the row policies, then publish the grants it computes.
    sys.argv = ['school_permissions', '--apply']
    school_permissions.main()
    print('Đã nạp dữ liệu và quyền vào ClickHouse.')


if __name__ == '__main__':
    os.environ.setdefault('MCP_CLICKHOUSE_DEMO', '0')
    main()
