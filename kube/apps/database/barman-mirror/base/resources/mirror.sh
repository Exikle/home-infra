#!/bin/sh
# Mirror the newest base backups of this cluster's barman server from Garage to R2, plus the WAL they need.
# Refuses to sync when the chain in Garage is incomplete, so R2 keeps its last good copy.
set -eu

cluster="${CLUSTER:?CLUSTER is not set}"
keep="${KEEP_BACKUPS:-3}"
server="${BARMAN_SERVER:-pg19}"
src="garage:${cluster}-barman/${server}"
dst="r2:${R2_BUCKET:?R2_BUCKET is not set}/${server}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
problems=0

fail() {
    echo "${cluster}: CHAIN: $*" >&2
    problems=$((problems + 1))
}

# Prints the position of a WAL segment name in the WAL sequence (log id * 256 + segment).
walpos() {
    echo $((0x$(echo "$1" | cut -c9-16) * 256 + 0x$(echo "$1" | cut -c17-24)))
}

rclone lsf --dirs-only "${src}/base/" | sed 's#/$##' | sort | tail -n "$keep" > "${work}/backups"
if [ ! -s "${work}/backups" ]; then
    echo "${cluster}: no base backups in ${src}" >&2
    exit 1
fi
rclone lsf -R --files-only "${src}/wals/" > "${work}/wals"

# Every segment name present, with .partial and .backup files left out.
sed 's#^.*/##' "${work}/wals" | grep -E '^[0-9A-F]{24}\.' | grep -v -E '\.(partial|[0-9A-F]{8}\.backup)' \
    | cut -c1-24 | sort -u > "${work}/segments"
# Segments that only exist as .partial (the last one of a timeline before a promotion).
sed 's#^.*/##' "${work}/wals" | grep -E '^[0-9A-F]{24}\.partial' | cut -c1-24 | sort -u > "${work}/partials"

oldest="$(head -n 1 "${work}/backups")"
begin=""
while read -r b; do
    info="$(rclone cat "${src}/base/${b}/backup.info")"
    status="$(echo "$info" | sed -n 's/^status=//p')"
    bwal="$(echo "$info" | sed -n 's/^begin_wal=//p')"
    ewal="$(echo "$info" | sed -n 's/^end_wal=//p')"
    [ "$b" = "$oldest" ] && begin="$bwal"
    [ "$status" = DONE ] || fail "backup ${b} has status '${status}'"
    [ -n "$bwal" ] || { fail "backup ${b} has no begin_wal"; continue; }
    for w in "$bwal" "$ewal"; do
        grep -qx "$w" "${work}/segments" || fail "backup ${b} needs ${w}, which is not in ${src}/wals"
    done
done < "${work}/backups"
[ -n "$begin" ] || { echo "${cluster}: ${oldest} has no begin_wal" >&2; exit 1; }

# From begin_wal on, each timeline must be gap-free, and each new timeline must start where the last ended.
btl="$(echo "$begin" | cut -c1-8)"
awk -v b="$begin" '$0 "" >= b ""' "${work}/segments" > "${work}/chain"
ptl=""
ppos=0
while read -r s; do
    tl="$(echo "$s" | cut -c1-8)"
    pos="$(walpos "$s")"
    if [ "$tl" = "$ptl" ]; then
        [ "$pos" -eq $((ppos + 1)) ] || fail "gap on timeline ${tl}: $((pos - ppos - 1)) segment(s) missing before ${s}"
    elif [ -n "$ptl" ]; then
        last="$ppos"
        p="$(grep "^${ptl}" "${work}/partials" | tail -n 1)"
        if [ -n "$p" ] && [ "$(walpos "$p")" -gt "$last" ]; then
            last="$(walpos "$p")"
        fi
        [ "$pos" -le $((last + 1)) ] || fail "timeline ${tl} starts at ${s}, but timeline ${ptl} ends earlier"
    fi
    ptl="$tl"
    ppos="$pos"
done < "${work}/chain"

# Every timeline in use from the oldest kept backup on needs its history file.
for tl in $( (echo "$btl"; cut -c1-8 "${work}/chain") | sort -u); do
    [ "$tl" = 00000001 ] && continue
    grep -qE "(^|/)${tl}\.history" "${work}/wals" || fail "timeline ${tl} has no ${tl}.history in ${src}/wals"
done

if [ "$problems" -gt 0 ]; then
    echo "${cluster}: ${problems} chain problem(s) in Garage; not syncing, R2 keeps its last copy" >&2
    exit 1
fi
echo "${cluster}: chain OK: $(wc -l < "${work}/backups") base backups, $(wc -l < "${work}/chain") segments from ${begin}"

# Keep the chosen base backups, every timeline history file, and WAL from begin_wal onward.
{
    sed 's#^\(.*\)$#/base/\1/**#' "${work}/backups"
    awk -v b="$begin" '{ n = $0; sub(/^.*\//, "", n); sub(/\..*$/, "", n);
        if ($0 ~ /\.history/ || n >= b) print "/wals/" $0 }' "${work}/wals"
} > "${work}/files"

echo "${cluster}: syncing $(wc -l < "${work}/files") entries from ${oldest}"
rclone sync "$src" "$dst" --include-from "${work}/files" --delete-excluded \
    --s3-no-check-bucket --transfers 8 --checkers 16 --stats-one-line --stats 0
