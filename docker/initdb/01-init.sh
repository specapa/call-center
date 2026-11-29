#!/bin/bash
# Инициализация кластера: роли, расширения, рабочие и тестовые базы.
# Запускается официальным entrypoint PostgreSQL только на пустом томе.
set -euo pipefail

if [ -z "${MIGRATOR_DB_PASSWORD:-}" ] || [ -z "${APP_DB_PASSWORD:-}" ]; then
  echo "MIGRATOR_DB_PASSWORD and APP_DB_PASSWORD are required" >&2
  exit 1
fi

psql_db() {
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$1" "${@:2}"
}

psql_db "$POSTGRES_DB" \
  -v migrator_password="$MIGRATOR_DB_PASSWORD" \
  -v app_password="$APP_DB_PASSWORD" \
  -f /sql/roles.sql

for extra in coldcall_test coldcall_migtest; do
  exists="$(psql -tA --username "$POSTGRES_USER" --dbname postgres \
    -c "SELECT 1 FROM pg_database WHERE datname='${extra}'")"
  if [ "$exists" != "1" ]; then
    psql_db postgres -c "CREATE DATABASE ${extra} OWNER coldcall_migrator"
  fi
  psql_db "$extra" \
    -v migrator_password="$MIGRATOR_DB_PASSWORD" \
    -v app_password="$APP_DB_PASSWORD" \
    -f /sql/roles.sql
done
