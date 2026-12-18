#!/bin/sh
# Runs inside the `backup` compose service: pg_dump every BACKUP_INTERVAL_SECONDS, keep BACKUP_KEEP_DAYS days.
set -eu
mkdir -p /backups
while true; do
  f="/backups/traceguard-$(date -u +%Y%m%dT%H%M%SZ).dump"
  if pg_dump --format=custom --no-owner --file="$f.part"; then
    mv "$f.part" "$f"
    echo "backup written: $f ($(du -h "$f" | cut -f1))"
  else
    rm -f "$f.part"
    echo "backup FAILED at $(date -u)" >&2
  fi
  find /backups -name 'traceguard-*.dump' -mtime +"${BACKUP_KEEP_DAYS:-14}" -delete
  sleep "${BACKUP_INTERVAL_SECONDS:-86400}"
done
