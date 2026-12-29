#!/usr/bin/env bash
# Puts a backup back. The data that is there now is kept beside it, until the next restore: as the database
# gem_bids_before_restore, or at Supabase as the schema gem_before_restore.
#   scripts/restore.sh backups/db-20261228-020000.dump
set -euo pipefail
dump=$(cd "$(dirname "${1:?Give the backup file, for example backups/db-20261228-020000.dump}")" && pwd)/$(basename "$1")
[ -f "$dump" ] || { echo "There is no such file: $1" >&2; exit 1; }
files="$(dirname "$dump")/files"
cd "$(dirname "$0")/.."

if docker compose --profile tools config --services | grep -x dbtools > /dev/null; then # the database is at Supabase
	# "|| return": otherwise bash stops inside the function, and the app is not started again.
	kept=gem_before_restore schema=gem
	db() { COMPOSE_PROGRESS=quiet docker compose run --rm -T dbtools "$@" || return; }
	check() { :; } # below, everything is one step at Supabase: if anything fails, nothing has changed
	swap() {
		db bash -c 'set -euo pipefail
			cat > /tmp/copy
			{
				echo "SET client_min_messages = warning;"
				echo "DROP SCHEMA IF EXISTS gem_before_restore CASCADE; ALTER SCHEMA gem RENAME TO gem_before_restore;"
				pg_restore --no-owner --no-acl -f - /tmp/copy
			} > /tmp/all.sql
			psql -X -q -v ON_ERROR_STOP=1 --single-transaction -f /tmp/all.sql > /dev/null' < "$dump" || return
	}
else
	kept=gem_bids_before_restore schema=public
	docker compose up -d --wait db
	db() { docker compose exec -T db "$@" || return; }
	sql() { db psql -v ON_ERROR_STOP=1 -qU gem -d postgres "$@" || return; }
	check() { # load it beside the live database first: if the file is damaged, nothing has changed
		sql -c 'DROP DATABASE IF EXISTS gem_bids_new' -c 'CREATE DATABASE gem_bids_new' || return
		db pg_restore -U gem -d gem_bids_new --no-owner --exit-on-error < "$dump" || return
	}
	swap() {
		sql -c 'DROP DATABASE IF EXISTS gem_bids_before_restore' \
			-c 'ALTER DATABASE gem_bids RENAME TO gem_bids_before_restore' \
			-c 'ALTER DATABASE gem_bids_new RENAME TO gem_bids' || return
	}
fi
db pg_restore --list < "$dump" > /dev/null || { echo "This file cannot be read. Nothing was changed." >&2; exit 1; }
if ! db pg_restore --list < "$dump" | grep " TABLE $schema bids " > /dev/null; then
	echo "This backup is from the other place: before or after the move to Supabase. Nothing was changed." >&2
	echo "docs/server-setup.md says how to use it, under 'The database at Supabase'." >&2
	exit 1
fi

echo "This replaces all bids, users and settings with the copy in $(basename "$dump")."
echo "What is there now is kept as $kept, until the next restore."
read -rp "Type RESTORE to go on: " answer
[ "$answer" = RESTORE ] || { echo "Nothing was changed."; exit 1; }
check

# Files are only added, never replaced, so this is safe while the app runs.
if [ -d "$files" ] && [ -n "$(ls -A "$files")" ]; then
	COPYFILE_DISABLE=1 tar -C "$files" -cf - . | docker compose run --rm -T --no-deps api tar -C /data --skip-old-files -xf -
fi

trap 'echo "The restore failed. Starting the app again with the data it had." >&2; docker compose up -d' ERR
docker compose stop web api worker
swap
trap - ERR
if ! docker compose up -d; then # also brings an older copy up to date
	docker compose logs --no-log-prefix --tail 5 setup >&2
	echo "The data is restored, but the app did not start. The reason is above." >&2
	exit 1
fi
echo "Restored. Log in and check the newest bids. Everyone must log in again if this copy is over 12 hours old."
echo "Now make a new backup with scripts/backup.sh. Until then the app thinks the last one is as old as this copy."
