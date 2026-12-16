#!/bin/sh
# Creates the least-privilege runtime role and the disposable test database.
# Table-level grants and append-only triggers are applied by the Alembic migration.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<EOSQL
CREATE ROLE soh_app LOGIN PASSWORD '${SOH_APP_DB_PASSWORD}' NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE DATABASE soh_test OWNER ${POSTGRES_USER};
REVOKE ALL ON DATABASE ${POSTGRES_DB} FROM PUBLIC;
REVOKE ALL ON DATABASE soh_test FROM PUBLIC;
GRANT CONNECT ON DATABASE ${POSTGRES_DB} TO soh_app;
GRANT CONNECT ON DATABASE soh_test TO soh_app;
EOSQL
for db in "$POSTGRES_DB" soh_test; do
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$db" -c "REVOKE CREATE ON SCHEMA public FROM PUBLIC;"
done
