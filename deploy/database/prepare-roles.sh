#!/bin/sh
# Creates the passwords and the roles of the services. Runs before every start and changes nothing
# the second time.
#
# It is the only one that works as the superuser. PostgreSQL lets it in through the Unix socket, which
# no other container has, so the superuser needs no password and cannot log in over the network.
set -eu

for role in owner api worker; do
    file="/run/rankwise/$role/password"
    if [ ! -s "$file" ]; then
        od -An -N32 -tx1 /dev/urandom | tr -d ' \n' >"$file.new"
        chmod 0440 "$file.new"
        mv "$file.new" "$file"
    fi
done

OWNER_PASSWORD="$(cat /run/rankwise/owner/password)"
API_PASSWORD="$(cat /run/rankwise/api/password)"
WORKER_PASSWORD="$(cat /run/rankwise/worker/password)"
export OWNER_PASSWORD API_PASSWORD WORKER_PASSWORD

psql --host=/var/run/postgresql --username=rankwise --dbname=rankwise \
    --no-psqlrc --quiet --single-transaction --set=ON_ERROR_STOP=1 <<'SQL'
\getenv owner_password OWNER_PASSWORD
\getenv api_password API_PASSWORD
\getenv worker_password WORKER_PASSWORD

-- A statement that fails is logged, and these contain passwords.
SET log_min_error_statement = panic;

SELECT format('CREATE ROLE %I', name)
FROM unnest(ARRAY['rankwise_owner', 'rankwise_api', 'rankwise_worker']) AS name
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = name)
\gexec

-- The owner runs the migrations. The other two get their rights from `rankwise grant-access`.
ALTER ROLE rankwise_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    PASSWORD :'owner_password';
ALTER ROLE rankwise_api LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    PASSWORD :'api_password';
ALTER ROLE rankwise_worker LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    PASSWORD :'worker_password';

-- Only a superuser may install it.
CREATE EXTENSION IF NOT EXISTS vector;

ALTER DATABASE rankwise OWNER TO rankwise_owner;
REVOKE ALL ON DATABASE rankwise, postgres, template1 FROM PUBLIC;
GRANT CONNECT ON DATABASE rankwise TO rankwise_api, rankwise_worker;

-- Earlier versions ran everything as this superuser, with a password that is in the repository. Their
-- tables get the new owner, and the password stops working.
SELECT format('ALTER TABLE %s OWNER TO rankwise_owner', relation.oid::regclass)
FROM pg_class AS relation
WHERE relation.relnamespace = 'public'::regnamespace
    AND relation.relkind IN ('r', 'p')
    AND relation.relowner = 'rankwise'::regrole
    AND NOT EXISTS (
        SELECT FROM pg_depend WHERE objid = relation.oid AND deptype = 'e'
    )
\gexec
ALTER ROLE rankwise PASSWORD NULL;
SQL

echo "roles are ready"
