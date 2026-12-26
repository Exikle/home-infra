#!/usr/bin/env bash
set -euo pipefail

p() { podman --remote=false "$@"; }
work=$(mktemp -d)
c=${work##*/}-t3-proof
cleanup() {
    p rm -f "$c" >/dev/null 2>&1 || true
    p network rm "$c" >/dev/null 2>&1 || true
    rm -rf -- "$work"
}
trap cleanup EXIT
install -d -m 700 "$work/data"
p network create --internal "$c" >/dev/null
p run -d --pull=never --name "$c" --network="$c" --userns=keep-id --read-only \
    --cap-drop=all --security-opt=no-new-privileges -p 127.0.0.1::3773 \
    --tmpfs /tmp:rw,size=2g -v "$work/data:/data" "${1:?pass the locally built image tag}" >/dev/null

read_state() {
    local address
    address=$(p port "$c" 3773/tcp)
    for _ in {1..25}; do
        if curl --noproxy '*' -fsS "http://$address/.well-known/t3/environment" 2>/dev/null \
            | jq -ce 'select(.environmentId != null) | [.environmentId,.label]'; then return; fi
        sleep 1
    done
    return 1
}
read_state >/dev/null
p exec "$c" id
p exec "$c" t3 --version
p exec "$c" opencode --version
p exec "$c" t3 environment name t3-artemis-local-proof
p exec "$c" git init -q /data/proof-project
p exec "$c" t3 project add --title t3-artemis-proof /data/proof-project
before=$(read_state)
p restart "$c" >/dev/null
[[ "$before" == "$(read_state)" ]]
python3 - "$work/data" <<'PY'
import sqlite3
import sys

with sqlite3.connect(f"file:{sys.argv[1]}/.t3/userdata/statev2.sqlite?mode=ro", uri=True) as db:
    assert db.execute("SELECT count(*) FROM projection_projects WHERE title = ?", ("t3-artemis-proof",)).fetchone() == (1,)
print("Environment ID, label and SQLite project survived restart.")
PY
