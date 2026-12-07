#!/usr/bin/env bash
# Prune the pg_dump files calevate-predeploy-backup takes before each deploy.
#
# Only names that script writes are touched (OWN_DUMP below, the same glob it prunes by), so
# a dump made by hand in the same directory, such as runbooks/backup-setup-vps.md's
# move.dump, is never deleted. Which of the two retention rules governs is stated once, in
# docs/DEPLOYMENT.md §7 "Pre-deploy dumps".
#
# They exist to undo one bad deploy, not to be a backup chain: recovery is wal-g to R2
# (D-927). Each one is a full copy of every client's data, so keeping them indefinitely is
# what DPDP's storage limitation asks us not to do. A dump is deleted only when it is
# BOTH outside the newest KEEP_LAST and older than KEEP_DAYS, so a quiet fortnight never
# leaves fewer than KEEP_LAST and a busy day never deletes yesterday's.
#
# Called by basebackup.sh after a successful push, as `postgres` (the directory is
# postgres 0700). Exit 0 with nothing to do is normal.
set -euo pipefail

DUMP_DIR=${PREDEPLOY_DUMP_DIR:-/var/backups/calevate}
KEEP_LAST=${PREDEPLOY_DUMP_KEEP_LAST:-5}
KEEP_DAYS=${PREDEPLOY_DUMP_KEEP_DAYS:-14}
# pre-deploy-<UTC %Y%m%dT%H%M%SZ>.dump; must equal OWN_DUMP in
# infra/privileged/sbin/calevate-predeploy-backup (tests/predeploy_dump_prune_test.py).
OWN_DUMP='pre-deploy-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z.dump'

[[ -d "$DUMP_DIR" ]] || exit 0
[[ "$KEEP_LAST" =~ ^[0-9]+$ && "$KEEP_DAYS" =~ ^[0-9]+$ ]] || {
  echo "prune-predeploy-dumps: KEEP_LAST and KEEP_DAYS must be whole numbers" >&2
  exit 2
}
# Base 10 explicitly: bash reads a leading zero as octal, and `08` is then an arithmetic
# error that `((...))` reports and carries on past, so the keep-newest guard would vanish.
KEEP_LAST=$(( 10#$KEEP_LAST ))
KEEP_DAYS=$(( 10#$KEEP_DAYS ))

cutoff=$(( $(date +%s) - KEEP_DAYS * 86400 ))
deleted=0
index=0
# Newest first by modification time; our names carry no newline, but -print0 keeps a stray
# name from splitting.
while IFS= read -r -d '' entry; do
  mtime=${entry%% *}
  path=${entry#* }
  index=$(( index + 1 ))
  (( index <= KEEP_LAST )) && continue
  (( ${mtime%.*} < cutoff )) || continue
  rm -f -- "$path"
  deleted=$(( deleted + 1 ))
done < <(find "$DUMP_DIR" -maxdepth 1 -type f -name "$OWN_DUMP" -printf '%T@ %p\0' | sort -z -rn)

logger -t calevate.backup -p daemon.info -- \
  "pre-deploy dumps pruned deleted=$deleted kept_last=$KEEP_LAST kept_days=$KEEP_DAYS" || true
echo "pre-deploy dumps pruned: deleted=$deleted"
