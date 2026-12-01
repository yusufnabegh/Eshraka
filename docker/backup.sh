#!/bin/sh
# Daily backup of both databases into ./backups, kept for 30 days.
# Copy the backups folder to an external drive or cloud folder as well.
set -e
while true; do
  stamp=$(date +%Y-%m-%d_%H%M)
  for db in eshraka_live eshraka_test; do
    pg_dump -h db -U "$POSTGRES_USER" -Fc "$db" > "/backups/${db}_${stamp}.dump"
    echo "backup written: ${db}_${stamp}.dump"
  done
  find /backups -name '*.dump' -mtime +30 -delete
  sleep 86400
done
