#!/bin/sh
# Creates the access token, and the passwords and roles of the services in the database. Runs before
# every start and changes nothing the second time.
#
# It is the only one that works as the superuser. PostgreSQL lets it in through the Unix socket, which
# no other container has, so the superuser needs no password and cannot log in over the network.
set -eu
export LC_ALL=C

# Writes standard input to a file that its group may read.
store() {
    cat >"$1.new"
    chmod 0440 "$1.new"
    mv "$1.new" "$1"
}

for role in owner api worker; do
    file="/run/rankwise/$role/password"
    [ -s "$file" ] || new-secret | store "$file"
done

# A token that somebody chose replaces the one that is there. Without one, that stays.
token_file=/run/rankwise/access/token
if [ -n "${RANKWISE_ACCESS_TOKEN:-}" ]; then
    case "$RANKWISE_ACCESS_TOKEN" in
        *[!!-~]*) usable=no ;;
        *) usable=yes ;;
    esac
    if [ "$usable" = no ] || [ "${#RANKWISE_ACCESS_TOKEN}" -lt 24 ]; then
        echo "RANKWISE_ACCESS_TOKEN needs at least 24 printable ASCII characters without spaces" >&2
        exit 1
    fi
    printf '%s' "$RANKWISE_ACCESS_TOKEN" | store "$token_file"
elif [ ! -s "$token_file" ]; then
    new-secret | store "$token_file"
fi
unset RANKWISE_ACCESS_TOKEN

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

echo "roles are ready. To print the access token, run: docker compose -f deploy/docker-compose.yml run --rm -T roles access-token"
