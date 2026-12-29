#!/usr/bin/env bash
# Saves the database and all uploaded files to the backups folder. The app keeps running.
# The result is told to the app, which warns the admins if it failed or if no backup comes for two days.
#   scripts/backup.sh                 BACKUP_DIR and KEEP_DAYS can be set before it.
set -euo pipefail
umask 077 # the copies hold prices and company papers: only this user may read them
cd "$(dirname "$0")/.."
dir=${BACKUP_DIR:-$PWD/backups}
keep=${KEEP_DAYS:-30}

tell_app() { # never stops the backup: the app may be off, and it notices by itself when no news comes
	docker compose exec -T api python -m app.backups "$@" < /dev/null > /dev/null 2>&1 ||
		echo "The app could not be told about this. It shows the backup before this one as the last." >&2
}
failed() {
	trap - ERR
	echo "$(date "+%F %T") BACKUP FAILED: $doing" >&2
	tell_app failed "$doing The reason is in the backup log on the server."
	exit 1
}
doing="The backup could not start."
trap failed ERR
mkdir -p "$dir/files"
if docker compose --profile tools config --services | grep -x dbtools > /dev/null; then # the database is at Supabase
	# "|| return": otherwise bash stops inside the function, and the failure is not reported.
	db() { COMPOSE_PROGRESS=quiet docker compose run --rm -T dbtools "$@" || return; }
	what=(-n gem --no-owner --no-acl)
	name=()
else
	db() { docker compose exec -T db "$@" || return; }
	what=(-U gem gem_bids)
	name=(-U gem -d gem_bids)
fi
rm -rf "$dir"/.incoming-* "$dir"/db-*.dump.part # left by a backup that was cut off

# The database first: every file it names is then already stored.
doing="The database could not be saved."
dump="$dir/db-$(date +%Y%m%d-%H%M%S).dump"
db pg_dump -Fc "${what[@]}" > "$dump.part"
db pg_restore --list < "$dump.part" > /dev/null # is it a whole, readable dump?
mv "$dump.part" "$dump"

# Uploaded files never change and are named after their content, so only new ones are copied, then checked.
doing="The database was saved, but the uploaded files could not be copied."
new=0 damaged=0 lost=0
backend=$(docker compose exec -T api printenv STORAGE_BACKEND)
if [ "$backend" = s3 ]; then
	echo "Files are in S3 and are not part of this backup. Turn on versioning for the bucket."
else
	list=$(mktemp) && have=$(mktemp) && missing=$(mktemp)
	docker compose exec -T api find /data -type f > "$have" # on its own line, so that a failure stops the backup
	sed -n -E 's#^/data/(.*/[0-9a-f]{64})$#\1#p' "$have" | LC_ALL=C sort > "$list"
	(cd "$dir/files" && find . -type f | sed 's#^\./##' | LC_ALL=C sort) > "$have"
	LC_ALL=C comm -23 "$list" "$have" > "$missing"
	if [ -s "$missing" ]; then
		incoming=$(mktemp -d "$dir/.incoming-XXXXXX")
		docker compose exec -T api tar -C /data -cf - -T - < "$missing" | tar -C "$incoming" -xf -
		while read -r file; do
			sum=$( (sha256sum "$incoming/$file" 2> /dev/null || shasum -a 256 "$incoming/$file") | cut -d' ' -f1)
			[ "$sum" = "${file##*/}" ] || { echo "This stored file is damaged: $file" >&2; damaged=$((damaged + 1)); continue; }
			mkdir -p "$dir/files/$(dirname "$file")"
			mv "$incoming/$file" "$dir/files/$file"
			new=$((new + 1))
		done < "$missing"
		rm -r "$incoming"
	fi
	db psql ${name[@]+"${name[@]}"} -tAc 'SELECT storage_key FROM stored_files WHERE removed_at IS NULL' | LC_ALL=C sort > "$list"
	(cd "$dir/files" && find . -type f | sed 's#^\./##' | LC_ALL=C sort) > "$have"
	LC_ALL=C comm -23 "$list" "$have" > "$missing"
	while read -r file; do
		echo "The database names a file that is not there: $file" >&2
		lost=$((lost + 1))
	done < "$missing"
	rm "$list" "$have" "$missing"
fi

doing="The backup was made, but old copies could not be removed."
find "$dir" -maxdepth 1 -name 'db-*.dump' -mtime "+$keep" -delete
if [ "$damaged$lost" != 00 ]; then
	echo "$(date "+%F %T") BACKUP NOT COMPLETE: $damaged files damaged, $lost missing. Look for them in an older copy." >&2
	tell_app failed "The database was saved, but $damaged uploaded files are damaged and $lost are missing. Their names are in the backup log on the server."
	exit 1
fi
echo "$(date "+%F %T") backup complete: $dump ($(du -h "$dump" | cut -f1 | tr -d ' ')), $new new files"
tell_app ok --file "$(basename "$dump")" --size "$(wc -c < "$dump" | tr -d " ")" --new-files "$new"
