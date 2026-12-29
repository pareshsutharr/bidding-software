#!/usr/bin/env bash
# Moves the database of this app to an empty Supabase project, and starts the app there.
#
# Before: in Supabase, make a project in the region nearest to you. Press Connect, choose "Session pooler",
# and put its line in .env, with the database password in it:
#   SUPABASE_OWNER_URL=postgresql://postgres.abcdefgh:PASSWORD@aws-0-ap-south-1.pooler.supabase.com:5432/postgres
# Then: scripts/move-to-supabase.sh
#
# The app is away for a few minutes. Every table is compared before the app starts again. The database on this
# computer stays as it was. If anything fails, the app starts again with it.
#   --rehearse   copies and compares only. The app keeps running where it is now.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
rehearse=${1:-}
say() { echo "$(date +%T) $*"; }
stop() { echo "$*" >&2; exit 1; }
value() { sed -n -E "s/^$1=//p" .env | tail -1 | tr -d "\r" | sed -E "s/^[\"'](.*)[\"']\$/\1/"; }

[ -f .env ] || stop "There is no .env file."
url=$(value SUPABASE_OWNER_URL)
[ -n "$url" ] || stop "Put SUPABASE_OWNER_URL in .env first. The top of this script says how."
[[ $url =~ ^postgres(ql)?://(postgres\.([a-z0-9]+)):(.+)@([a-z0-9.-]+\.pooler\.supabase\.com):5432/postgres(\?.*)?$ ]] ||
	stop "SUPABASE_OWNER_URL is not a Session pooler line. It looks like postgresql://postgres.abcdefgh:PASSWORD@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"
owner=${BASH_REMATCH[2]} ref=${BASH_REMATCH[3]} owner_password=${BASH_REMATCH[4]} host=${BASH_REMATCH[5]}
case $owner_password in *YOUR-PASSWORD* | *\[*\]*) stop "Write the database password into SUPABASE_OWNER_URL in place of [YOUR-PASSWORD]." ;; esac
compose=$(value COMPOSE_FILE)
case $compose in *supabase*) stop "This app already uses Supabase." ;; esac

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
password=$(openssl rand -hex 24)
# "|| return": otherwise bash stops inside the function, and the app is not started again.
# Passwords go in by the environment, never on a command line, where other users of this computer could see them.
at_supabase() { # USER PASSWORD, then the psql options
	PGUSER=$1 PGPASSWORD=$2 PGHOST=$host docker run --rm -i -e PGUSER -e PGPASSWORD -e PGHOST -e PGDATABASE=postgres \
		-e PGSSLMODE=verify-full -e PGSSLROOTCERT=/ca.crt -v "$PWD/backend/app/supabase-ca.crt:/ca.crt:ro" \
		postgres:17 psql -X -v ON_ERROR_STOP=1 "${@:3}" || return
}
here() { docker compose exec -T db "$@" || return; }

say "Checking the Supabase project…"
at_supabase "$owner" "$owner_password" -qtA > "$work/check" <<-'SQL' || stop "Supabase did not accept the connection. Check the password in SUPABASE_OWNER_URL."
	SELECT count(*) FROM pg_tables WHERE schemaname = 'gem';
SQL
[ "$(cat "$work/check")" = 0 ] || stop "This project already has this app's tables (schema gem). Use an empty project, so that nothing is overwritten."

switched= stopped= loaded=
back() {
	trap - ERR
	echo "The move failed. The app goes on with the database on this computer." >&2
	# The project was empty before, and nobody has used the copy yet. Without it, this script can run again.
	[ -z "$loaded" ] || at_supabase "$owner" "$owner_password" -qc 'DROP SCHEMA gem CASCADE' > /dev/null 2>&1 || true
	[ -z "$switched" ] || cp "$work/env" .env
	here dropdb -U gem --if-exists gem_moving > /dev/null 2>&1 || true
	[ -z "$stopped" ] || docker compose up -d
	exit 1
}
trap back ERR
if [ "$rehearse" != --rehearse ]; then
	say "Stopping the app, so that nothing changes during the copy…"
	stopped=yes
	docker compose stop web api worker
fi

say "Copying the database…"
# In a copy on this side, the tables move from "public", which Supabase's web address can show, to "gem", which it cannot.
here dropdb -U gem --if-exists gem_moving 2> /dev/null
here createdb -U gem gem_moving
here sh -c 'pg_dump -U gem -Fc gem_bids | pg_restore -U gem -d gem_moving --no-owner --no-acl --exit-on-error'
here psql -U gem -d gem_moving -qc 'ALTER SCHEMA public RENAME TO gem'
here pg_dump -U gem -n gem --no-owner --no-acl gem_moving |
	sed -E '/^CREATE SCHEMA gem;$/d; /^\\(un)?restrict /d' > "$work/data.sql"
here psql -X -U gem -d gem_moving < scripts/db-sums.sql > "$work/here"

at_supabase "$owner" "$owner_password" -q > /dev/null <<-SQL
	SET client_min_messages = warning;
	BEGIN;
	DO \$\$ BEGIN
	  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'gem_app') THEN CREATE ROLE gem_app; END IF;
	END \$\$;
	ALTER ROLE gem_app LOGIN PASSWORD '$password' NOCREATEDB NOCREATEROLE;
	ALTER ROLE gem_app SET search_path = gem;
	GRANT gem_app TO postgres WITH INHERIT TRUE, SET TRUE;
	GRANT CREATE ON DATABASE postgres TO gem_app; -- to put a backup back beside the data that is there
	CREATE SCHEMA IF NOT EXISTS gem AUTHORIZATION gem_app;
	COMMIT;
SQL
user=gem_app.$ref
for try in 1 2 3 4 5 6; do # a new login can take a moment to be known
	at_supabase "$user" "$password" -qtAc 'SELECT 1' > /dev/null 2>&1 && break
	[ "$try" -lt 6 ] || { echo "The app's own login at Supabase does not work." >&2; false; }
	sleep 5
done
loaded=yes
at_supabase "$user" "$password" -q --single-transaction < "$work/data.sql" > /dev/null

say "Comparing every table…"
at_supabase "$user" "$password" < scripts/db-sums.sql > "$work/there"
diff "$work/here" "$work/there" > "$work/diff" || { head -20 "$work/diff" >&2; false; }
[ "$(grep -c ' ' "$work/there")" -ge 40 ]
at_supabase "$user" "$password" -qc ANALYZE > /dev/null 2>&1
here dropdb -U gem gem_moving
say "The same: $(grep -c ' ' "$work/there") checks, $(du -h "$work/data.sql" | cut -f1 | tr -d ' ') of data."

cp .env "$work/env"
if [ "$rehearse" = --rehearse ]; then
	trap - ERR
	printf 'SUPABASE_DB_HOST=%s\nSUPABASE_DB_USER=%s\nSUPABASE_DB_PASSWORD=%s\n' "$host" "$user" "$password" > .env.rehearsal
	say "Rehearsal done. The app was not changed. The login of the copy is in .env.rehearsal."
	exit 0
fi

switched=yes
{
	grep -v -E '^(SUPABASE_[A-Z_]*|COMPOSE_FILE)=' "$work/env" | grep -v '^# The database at Supabase' || true
	echo "# The database at Supabase (scripts/move-to-supabase.sh, $(date +%F))"
	echo "COMPOSE_FILE=${compose:-compose.yaml}:compose.supabase.yaml"
	printf 'SUPABASE_DB_HOST=%s\nSUPABASE_DB_USER=%s\nSUPABASE_DB_PASSWORD=%s\n' "$host" "$user" "$password"
} > "$work/new"
docker compose stop db
cat "$work/new" > .env
say "Starting the app with Supabase…"
docker compose up -d --wait api
trap - ERR
docker compose up -d
say "Done. The app now uses Supabase. SUPABASE_OWNER_URL was removed from .env, because the app does not need it."
echo "Make a backup now: scripts/backup.sh. Supabase's free plan makes none."
echo "The old database is still on this computer, as it was today: the volume of the service db."
