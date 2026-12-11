#!/usr/bin/env bash
set -euo pipefail

rehearsal=false
case "${1-}:$#" in
  :0) ;;
  --rehearsal:1) rehearsal=true ;;
  *) echo 'Usage: copy.sh [--rehearsal]' >&2; exit 2 ;;
esac

umask 077
state=/var/lib/forgejo
reference=/var/lib/forgejo-source-reference
packages=$state/data/packages
src=root@10.10.99.24
transport=(ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/etc/ssh/ssh_known_hosts)
log=$(mktemp "$reference/cutover-copy-$(date -u +%Y%m%dT%H%M%SZ).XXXXXXXX.log")
printf 'Copy log: %s\n' "$log"
exec > >(tee -a "$log") 2>&1
set -x

for unit in forgejo forgejo-secrets sshd-git; do
  test "$(systemctl show "$unit" -p ActiveState --value)" = inactive
done
test ! -e /var/lib/forgejo-cutover-approved
stat "$packages/." >/dev/null
test "$(findmnt -n -t nfs,nfs4 -M "$packages" -o SOURCE)" = 10.10.99.100:/mnt/atlas/forgejo-packages
if ! "$rehearsal"; then
  # shellcheck disable=SC2016 # Expand systemctl on CT 105, not on hestia.
  "${transport[@]}" -n "$src" 'test "$(systemctl show forgejo.service -p ActiveState --value)" = inactive'
fi

# Rsync needs SSH stdin for its protocol. Only the rsync client inherits /dev/null.
rs=(rsync -aHAX --numeric-ids --stats -e "${transport[*]}")
"${rs[@]}" --delete --exclude=/backups --exclude=/data/repo-archive \
  --exclude=/data/forgejo.db --exclude='/data/forgejo.db-*' --exclude=/data/packages \
  --exclude=/custom/conf --exclude=/.ssh \
  --exclude='/custom/public/assets/css/theme-anthracite*.css' \
  --exclude='/custom/public/assets/css/theme-solarized*.css' \
  "$src:/var/lib/forgejo/" "$state/" </dev/null
"${rs[@]}" --delete "$src:/var/lib/forgejo/data/packages/" "$packages/" </dev/null
"${rs[@]}" --delete "$src:/home/git/.ssh/" "$state/.ssh/" </dev/null
"${rs[@]}" --chown=root:root --chmod=F600 "$src:/etc/forgejo/app.ini" "$reference/app.ini" </dev/null
"${rs[@]}" "$src:/etc/ssh/ssh_host_*" /var/lib/forgejo-hostkeys/ </dev/null

snapshot=$(mktemp "$state/data/.forgejo.db.XXXXXXXX")
trap 'rm -f -- "$snapshot"' EXIT
"${transport[@]}" -n "$src" 'python3 -c '\''import sqlite3,sys; src=sqlite3.connect("file:/var/lib/forgejo/data/forgejo.db?mode=ro",uri=True,timeout=30); dst=sqlite3.connect(":memory:"); src.backup(dst); sys.stdout.buffer.write(dst.serialize())'\''' > "$snapshot"
nix shell --offline nixpkgs#python3 -c python3 - "$snapshot" <<'PY'
import sqlite3, sys
with sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True) as db:
    result = db.execute("PRAGMA quick_check").fetchall()
    if result != [("ok",)]:
        raise SystemExit(f"SQLite quick_check failed: {result}")
print("SQLite quick_check: ok")
PY
chown 103:112 "$snapshot"
chmod 0600 "$snapshot"
if "$rehearsal"; then
  mv -T "$snapshot" "$state/data/forgejo.db-rehearsal"
else
  rm -f -- "$state/data/forgejo.db-wal" "$state/data/forgejo.db-shm"
  mv -T "$snapshot" "$state/data/forgejo.db"
fi
trap - EXIT
set +x
printf 'COPY COMPLETE\n'
