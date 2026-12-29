#!/bin/sh
# Create .env with random ClickHouse passwords. Refuses to replace an existing file.
set -eu
cd "$(dirname "$0")"
[ ! -e .env ] || { echo ".env đã có, không ghi đè." >&2; exit 1; }
umask 077
r() { openssl rand -hex 24; }
cat > .env <<END
CLICKHOUSE_OWNER_PASSWORD=$(r)
CLICKHOUSE_AUTH_READER_PASSWORD=$(r)
CLICKHOUSE_QUERY_RUNNER_PASSWORD=$(r)
POSTGRES_OLTP_URL=
LLM_PROVIDER=anthropic
LLM_MODEL=claude-haiku-5-5
WIDGET_API_KEY=
WIDGET_PERSONA=gd_minhtri
WIDGET_SWITCH_ACCOUNTS=0
CHAT_PORT=8010
END
echo "Đã tạo .env. Điền POSTGRES_OLTP_URL và WIDGET_API_KEY."
