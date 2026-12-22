#!/bin/sh
# Mirror the newest base backups of each barman server from Garage to R2, plus the WAL they need.
set -eu

keep="${KEEP_BACKUPS:-3}"
server="${BARMAN_SERVER:-pg19}"
work="$(mktemp -d)"
status=0

for cluster in artemis frostlink; do
    src="garage:${cluster}-barman/${server}"
    dst="r2${cluster}:${cluster}-kopiur/barman/${server}"

    rclone lsf --dirs-only "${src}/base/" | sed 's#/$##' | sort | tail -n "$keep" > "${work}/backups"
    if [ ! -s "${work}/backups" ]; then
        echo "${cluster}: no base backups in ${src}, skipping" >&2
        status=1
        continue
    fi

    oldest="$(head -n 1 "${work}/backups")"
    begin="$(rclone cat "${src}/base/${oldest}/backup.info" | sed -n 's/^begin_wal=//p')"
    if [ -z "$begin" ]; then
        echo "${cluster}: ${oldest} has no begin_wal, skipping" >&2
        status=1
        continue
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
        --s3-no-check-bucket --transfers 8 --checkers 16 --stats-one-line --stats 0 || status=1
done

rm -rf "$work"
exit "$status"
