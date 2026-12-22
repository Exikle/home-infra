#!/bin/sh
# Mirror the newest base backups of this cluster's barman server from Garage to R2, plus the WAL they need.
set -eu

cluster="${CLUSTER:?CLUSTER is not set}"
keep="${KEEP_BACKUPS:-3}"
server="${BARMAN_SERVER:-pg19}"
src="garage:${cluster}-barman/${server}"
dst="r2:${R2_BUCKET:?R2_BUCKET is not set}/${server}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

rclone lsf --dirs-only "${src}/base/" | sed 's#/$##' | sort | tail -n "$keep" > "${work}/backups"
if [ ! -s "${work}/backups" ]; then
    echo "${cluster}: no base backups in ${src}" >&2
    exit 1
fi

oldest="$(head -n 1 "${work}/backups")"
begin="$(rclone cat "${src}/base/${oldest}/backup.info" | sed -n 's/^begin_wal=//p')"
if [ -z "$begin" ]; then
    echo "${cluster}: ${oldest} has no begin_wal" >&2
    exit 1
fi

# Keep the chosen base backups, every timeline history file, and WAL from begin_wal onward.
{
    sed 's#^\(.*\)$#/base/\1/**#' "${work}/backups"
    rclone lsf -R --files-only "${src}/wals/" \
        | awk -v b="$begin" '{ n = $0; sub(/^.*\//, "", n); sub(/\..*$/, "", n);
            if ($0 ~ /\.history/ || n >= b) print "/wals/" $0 }'
} > "${work}/files"

echo "${cluster}: $(wc -l < "${work}/backups") base backups from ${oldest}, WAL from ${begin}, $(wc -l < "${work}/files") entries"
rclone sync "$src" "$dst" --include-from "${work}/files" --delete-excluded \
    --s3-no-check-bucket --transfers 8 --checkers 16 --stats-one-line --stats 0
