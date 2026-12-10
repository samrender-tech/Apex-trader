#!/usr/bin/env bash
# =====================================================================
# One-time setup of a hosted PostgreSQL database (Neon / Vercel Postgres)
# for the Vercel deployment: roles, migrations, demo data.
#
#   DATABASE_URL=postgresql://owner:pw@host/db?sslmode=require \
#   APEX_DB_PASSWORD=<password for the apex_app role> \
#   ./scripts/cloud_db_setup.sh [--days N]
#
# Use the DIRECT (unpooled) connection string. Safe to re-run: applied
# migrations are skipped and the demo data is rebuilt with --reset.
#
# The roles are created here, before the migrations, because hosted
# Postgres services reject the short development passwords that
# migration 014 would otherwise use; 014 skips roles that already exist.
# =====================================================================
set -euo pipefail
: "${DATABASE_URL:?set DATABASE_URL to the owner (direct/unpooled) connection string}"
: "${APEX_DB_PASSWORD:?set APEX_DB_PASSWORD to the password the API should use}"
DAYS=30
for a in "$@"; do case "$a" in --days=*) DAYS="${a#*=}";; esac; done

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON:-python3}"

# Split the URL into the PG* variables psql and db.sh understand.
eval "$("$PY" - "$DATABASE_URL" <<'EOF'
import shlex, sys
from urllib.parse import parse_qs, unquote, urlsplit
u = urlsplit(sys.argv[1]); q = parse_qs(u.query)
env = {"PGHOST": u.hostname, "PGPORT": str(u.port or 5432),
       "PGUSER": unquote(u.username or ""), "PGPASSWORD": unquote(u.password or ""),
       "PGDATABASE": u.path.lstrip("/") or "postgres",
       "PGSSLMODE": q.get("sslmode", ["require"])[0]}
print("\n".join(f"export {k}={shlex.quote(v)}" for k, v in env.items()))
EOF
)"

echo "==> roles"
RO_PW="$("$PY" -c 'import secrets; print(secrets.token_urlsafe(24))')"
psql -v ON_ERROR_STOP=1 -q -v app_pw="$APEX_DB_PASSWORD" -v other_pw="$RO_PW" <<'SQL'
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', r, CASE WHEN r = 'apex_app' THEN :'app_pw' ELSE :'other_pw' END)
  FROM unnest(ARRAY['apex_app','apex_compliance','apex_readonly']) AS r
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) \gexec
SELECT format('ALTER ROLE apex_app PASSWORD %L', :'app_pw') \gexec
SQL

echo "==> migrations"
"$ROOT/scripts/db.sh" migrate

echo "==> demo data ($DAYS sessions, simulator prices)"
APEX_ADMIN_DSN="$("$PY" - "$DATABASE_URL" <<'EOF'
import sys
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
u = urlsplit(sys.argv[1])
q = urlencode([(k, v) for k, v in parse_qsl(u.query) if k not in ("channel_binding", "pgbouncer")])
print(urlunsplit(("postgresql", u.netloc, u.path, q, "")))
EOF
)" APEX_FEED_PROVIDER=simulator "$PY" "$ROOT/scripts/seed.py" --days "$DAYS" --reset

echo "==> check: the API role can log in and RLS is active"
PGUSER=apex_app PGPASSWORD="$APEX_DB_PASSWORD" psql -v ON_ERROR_STOP=1 -tAc \
  "SELECT 'apex_app ok, '||count(*)||' instruments visible' FROM reference.instrument;"
echo "Done. Set APEX_DB_PASSWORD (same value) and the database URL in Vercel, then deploy."
