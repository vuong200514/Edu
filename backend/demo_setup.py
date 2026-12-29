"""One-time setup for the demo: sample records in PostgreSQL, then everything the chat needs in ClickHouse.

Never point it at a real company database. The seed step drops and recreates its tables.
For a real source use backend.load_school, which only reads it.
"""
from backend import load_school
from backend.analytics_engine import engine
from backend.permission_source import source_database


def main():
    loaded = engine._get_client('owner').command(
        'SELECT count() FROM system.databases WHERE name = {db:String}', parameters={'db': source_database()})
    if int(loaded) and engine.is_populated():
        print('Đã có dữ liệu mẫu, bỏ qua bước nạp.')
        return
    from db.seed_postgres import main as seed
    seed()
    load_school.main()


if __name__ == '__main__':
    main()
