#!/bin/sh
# The Docker Compose `backup` service: a daily pg_dump into /backups, made with the database's
# own pg_dump version, keeping the newest $PM_BACKUP_KEEP. Each success is marked in the database, so
# the dashboard warns the admins when the backups stop. Restore a backup with pg_restore.
set -u
# The dumps hold everyone's data: readable by their owner only.
umask 077

KEEP="${PM_BACKUP_KEEP:-14}"
EVERY="${PM_BACKUP_EVERY_SECONDS:-86400}"
mkdir -p /backups

# The same marks the app leaves when it makes the backups itself (storage/status.py), in UTC
# without a time zone, as the app stores every timestamp.
mark() {
  psql --quiet --no-psqlrc --set=ON_ERROR_STOP=1 --command \
    "INSERT INTO service_status (name, at) VALUES ('$1', timezone('utc', now()))
     ON CONFLICT (name) DO UPDATE SET at = excluded.at" \
    || echo "Could not record the $1 mark in the database" >&2
}

# The names hold the date and time after the prefix (price_monitor- before 0.9.0), so a
# reverse sort of what follows it puts the newest first.
newest_first() {
  grep -E '^price[-_]monitor-.*\.dump$' |
    awk '{ stamp = $0; sub(/^price[-_]monitor-/, "", stamp); print stamp, $0 }' |
    sort -r | cut -d' ' -f2
}

while true; do
  file="/backups/price-monitor-$(date -u +%Y%m%d-%H%M%S).dump"
  if pg_dump --format=custom --file="$file.part" && mv "$file.part" "$file"; then
    echo "Backup written: $file"
    mark backup
  else
    echo "Backup failed" >&2
    rm -f "$file.part"
  fi
  ls -1 /backups | newest_first | tail -n +$((KEEP + 1)) |
    while read -r old; do rm -f "/backups/$old"; done
  sleep "$EVERY"
done
