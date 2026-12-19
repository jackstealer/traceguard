#!/bin/bash
# Copies the database and uploaded files off this server to S3. Run as root on the Docker host.
#   backup-s3.sh BUCKET REGION            back up now
#   backup-s3.sh --install BUCKET REGION  back up every 6 hours through a systemd timer
# The server may only add objects: it cannot read, list or delete earlier backups.
set -euo pipefail
SELF=$(readlink -f "$0"); APP=$(dirname "$SELF")/../..

if [ "${1:-}" = --install ]; then
  cat > /etc/systemd/system/traceguard-backup.service <<UNIT
[Unit]
Description=TraceGuard backup to S3
After=docker.service network-online.target
Wants=network-online.target
[Service]
Type=oneshot
ExecStart=/bin/bash $SELF $2 $3
UNIT
  cat > /etc/systemd/system/traceguard-backup.timer <<UNIT
[Unit]
Description=TraceGuard backup to S3 every 6 hours
[Timer]
OnCalendar=00/6:15
Persistent=true
[Install]
WantedBy=timers.target
UNIT
  systemctl daemon-reload && systemctl enable --now traceguard-backup.timer
  exit
fi

BUCKET=$1 REGION=$2
cd "$APP"
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
# Written to disk first, so a failed dump never leaves a partial object in S3.
# The `backup` container knows how to reach the database, whether local or RDS.
docker compose exec -T backup pg_dump --format=custom --no-owner > "$TMP/database.dump"
docker compose exec -T backup pg_restore --list < "$TMP/database.dump" > /dev/null
docker compose exec -T backend tar -C /data -cz . > "$TMP/files.tar.gz"
NOW=$(date -u +%Y/%m/%d/%H%M%SZ)
for f in database.dump files.tar.gz; do
  aws s3 cp "$TMP/$f" "s3://$BUCKET/$NOW/$f" --region "$REGION" --only-show-errors
done
echo "backup written: s3://$BUCKET/$NOW/ ($(du -sh "$TMP" | cut -f1))"
