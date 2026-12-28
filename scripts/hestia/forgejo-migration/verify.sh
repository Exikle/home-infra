#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C

rehearsal=false
case "${1-}:$#" in
  :0) ;;
  --rehearsal:1) rehearsal=true ;;
  *) echo 'Usage: verify.sh [--rehearsal]' >&2; exit 2 ;;
esac

state=/var/lib/forgejo
src=root@10.10.99.24
transport=(ssh -n -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/etc/ssh/ssh_known_hosts)
db=$state/data/forgejo.db
if "$rehearsal"; then
  db=$state/data/forgejo.db-rehearsal
fi
umask 077
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT

repo_refs() (
  set -euo pipefail
  local LC_ALL=C
  export LC_ALL
  cd /var/lib/forgejo/data/forgejo-repositories
  find . -mindepth 2 -maxdepth 2 -type d -name '*.git' -print0 | sort -z |
    while IFS= read -r -d '' repo; do
      printf 'repo %s\n' "$repo"
      runuser -u git -- "$1" -C "$repo" for-each-ref --sort=refname --format='%(objectname) %(refname)'
    done
)
package_files() (
  set -euo pipefail
  local LC_ALL=C
  export LC_ALL
  cd /var/lib/forgejo/data/packages
  find . -type f -printf '%P\t%s\n' | sort
)

forgejo_path=$(systemctl show forgejo.service -p Environment --value | tr ' ' '\n' | sed -n 's/^PATH=//p')
git_bin=$(PATH="$forgejo_path" command -v git)
"${transport[@]}" "$src" "$(declare -f repo_refs); repo_refs /usr/bin/git" > "$tmp/source-refs"
repo_refs "$git_bin" > "$tmp/target-refs"
if ! diff -u --label 'CT 105 refs' --label 'hestia refs' "$tmp/source-refs" "$tmp/target-refs"; then
  echo 'Repository refs differ. During rehearsal, a live push can change these refs. Re-copy and verify.' >&2
  exit 1
fi
printf 'Repository refs match (%s repositories)\n' "$(grep -c '^repo ' "$tmp/target-refs")"

stat "$state/data/packages/." >/dev/null
package_source=$(findmnt -n -t nfs,nfs4 -M "$state/data/packages" -o SOURCE)
grep -Fxq '10.10.99.100:/mnt/atlas/forgejo-packages' <<< "$package_source"
"${transport[@]}" "$src" "$(declare -f package_files); package_files" > "$tmp/source-packages"
package_files > "$tmp/target-packages"
diff -u --label 'CT 105 package files and sizes' --label 'Atlas package files and sizes' "$tmp/source-packages" "$tmp/target-packages"
printf 'Package files and sizes match (%s files)\n' "$(wc -l < "$tmp/target-packages")"

sql=
for table in repository user package package_version package_file package_blob issue comment action_run release; do
  sql+="SELECT '$table', count(*) FROM \"$table\";"
done
printf -v source_sql '%q' "$sql"
"${transport[@]}" "$src" "sqlite3 -readonly /var/lib/forgejo/data/forgejo.db $source_sql" > "$tmp/source-counts"
nix shell --offline nixpkgs#python3 -c python3 - "$db" "$sql" > "$tmp/target-counts" <<'PY'
import sqlite3, sys
with sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True) as db:
    result = db.execute("PRAGMA quick_check").fetchall()
    if result != [("ok",)]:
        raise SystemExit(f"SQLite quick_check failed: {result}")
    for statement in sys.argv[2].split(';'):
        if statement:
            for table, total in db.execute(statement):
                print(f"{table}|{total}")
PY
printf 'SQLite quick_check: ok\n'
if diff -u --label 'CT 105 SQLite counts' --label 'hestia SQLite counts' "$tmp/source-counts" "$tmp/target-counts"; then
  printf 'SQLite row counts match (table|rows):\n'
  cat "$tmp/target-counts"
elif "$rehearsal"; then
  printf 'SQLite row counts differ during live rehearsal. The outage requires an exact match.\n'
else
  exit 1
fi
printf 'VERIFY OK\n'
