#!/usr/bin/env bash
# Convert the Forgejo SQLite database to PostgreSQL.
#   to-postgres.sh rehearsal   writes only to the scratch database forgejo_rehearsal and leaves Forgejo running
#   to-postgres.sh final       writes to the empty database forgejo and needs forgejo and sshd-git stopped
# Run as root on hestia, inside: nix shell nixpkgs#pgloader nixpkgs#sqlite nixpkgs#python3 nixpkgs#zstd
set -euo pipefail
umask 077

mode=${1:?usage: to-postgres.sh rehearsal|final}
script_sha=$(sha256sum "$0" | cut -d' ' -f1)
if [[ -n ${EXPECTED_SHA256:-} && $EXPECTED_SHA256 != "$script_sha" ]]; then echo "Script sha256 $script_sha does not match the expected $EXPECTED_SHA256" >&2; exit 1; fi
echo "script sha256: $script_sha"
live=/var/lib/forgejo
ref=/var/lib/forgejo-source-reference
case $mode in
  rehearsal) db=forgejo_rehearsal ;;
  final) db=forgejo ;;
  *) echo "usage: to-postgres.sh rehearsal|final" >&2; exit 2 ;;
esac

unit_bin() { systemctl show "$1" -p ExecStart --value | sed -n 's/^{ path=\([^ ;]*\) ;.*/\1/p'; }
forgejo=$(unit_bin forgejo.service)
pgbin=$(dirname "$(unit_bin postgresql.service)")
path=$(systemctl show forgejo.service -p Environment --value | tr ' ' '\n' | sed -n 's/^PATH=//p')
test -x "$forgejo"
test -x "$pgbin/psql"
test -n "$path"
for tool in pgloader sqlite3 python3 zstd; do command -v "$tool" >/dev/null; done

state() { systemctl show "$1" -p ActiveState --value; }
if [[ $mode == final ]]; then
  [[ $(state forgejo.service) == inactive && $(state sshd-git.service) == inactive ]] || { echo "Stop forgejo and sshd-git first" >&2; exit 1; }
else
  [[ $(state forgejo.service) == active ]] || { echo "rehearsal expects Forgejo to be serving" >&2; exit 1; }
fi

as_pg() { runuser -u postgres -- "$@"; }
psql_db() { as_pg "$pgbin/psql" -X -q -w -h /run/postgresql -v ON_ERROR_STOP=1 -d "$1" "${@:2}"; }

work=$(mktemp -d "/tmp/forgejo-pg-$mode.XXXXXXXX")
chmod 0700 "$work"
chown postgres:postgres "$work"
trap 'rm -rf -- "$work"' EXIT
stamp=$(date -u +%Y-%m-%dT%H%M%SZ)
log() { printf '%s %-34s %4ss\n' "$(date -u +%H:%M:%S)" "$1" "$SECONDS"; }
echo "mode=$mode database=$db forgejo=$("$forgejo" --version | head -1) pgloader=$(pgloader --version | head -1)"
log start

python3 - "$live" "$work" <<'PY'
import sqlite3, sys
live, work = sys.argv[1:]
with sqlite3.connect(f'file:{live}/data/forgejo.db?mode=ro', uri=True, timeout=30) as source, sqlite3.connect(f'{work}/snapshot.db') as dest:
    source.backup(dest)
    assert dest.execute('PRAGMA quick_check').fetchall() == [('ok',)]
PY
log "snapshot (backup API, quick_check ok)"

if [[ $mode == final ]]; then keep=$ref; else keep=$work; fi
install -m 0600 "$work/snapshot.db" "$keep/forgejo-pre-postgres-$stamp.sqlite3"
sqlite3 -readonly "file:$work/snapshot.db?immutable=1" '.dump lost_and_found' | zstd -q -o "$keep/lost_and_found-$stamp.sql.zst"
chmod 0600 "$keep/lost_and_found-$stamp.sql.zst"
want=$(sqlite3 -readonly "file:$work/snapshot.db?immutable=1" 'SELECT count(*) FROM lost_and_found')
zstd -dc -- "$keep/lost_and_found-$stamp.sql.zst" | sqlite3 "$work/restore-check.db"
test "$(sqlite3 "$work/restore-check.db" 'SELECT count(*) FROM lost_and_found')" = "$want"
test "$(sqlite3 "$work/restore-check.db" "SELECT count(*) FROM sqlite_schema WHERE type='table'")" = 1
rm -f "$work/restore-check.db"
cmp -s "$work/snapshot.db" "$keep/forgejo-pre-postgres-$stamp.sqlite3"
sha256sum "$keep/lost_and_found-$stamp.sql.zst" "$keep/forgejo-pre-postgres-$stamp.sqlite3"
echo "lost_and_found rows exported and restored: $want"
log "recovery table exported and checked"

cp --reflink=auto "$work/snapshot.db" "$work/doctor.db"
cp --reflink=auto "$work/snapshot.db" "$work/load.db"
sqlite3 -bail "$work/load.db" <<'SQL'
BEGIN;
CREATE TEMP TABLE guard AS SELECT count(*) AS n FROM action_run_job WHERE (id = 292 AND run_id = 95 AND status = 22) OR (id = 298 AND run_id = 96 AND status = 13);
SELECT CASE WHEN n = 2 THEN 'guard ok: the two known corrupt rows are present' ELSE json_extract('x', '$') END FROM guard;
DELETE FROM action_run_job WHERE id IN (292, 298);
SELECT CASE WHEN changes() = 2 THEN 'deleted 2 rows by id from the load copy' ELSE json_extract('x', '$') END;
COMMIT;
SQL
test "$(sqlite3 -readonly "file:$work/snapshot.db?immutable=1" 'SELECT count(*) FROM action_run_job')" = "$(( $(sqlite3 -readonly "file:$work/load.db?immutable=1" 'SELECT count(*) FROM action_run_job') + 2 ))"
test "$(sqlite3 -readonly "file:$work/load.db?immutable=1" 'SELECT count(*) FROM action_run_job WHERE id IN (292, 298)')" = 0
mkdir -p "$work"/{data,custom,log}
for name in forgejo-repositories attachments avatars repo-avatars repo-archive home lfs; do
  cp -a --reflink=always "$live/data/$name" "$work/data/$name"
done
mkdir -p "$work/data/packages"
cp -a --reflink=always "$live/.ssh" "$work/.ssh"
python3 - "$live" "$work" "$db" <<'PY'
import configparser, pathlib, sys
live, work, db = sys.argv[1:]
raw = pathlib.Path(live, 'custom/conf/app.ini').read_text()
def build(database, name):
    config = configparser.ConfigParser(interpolation=None, delimiters=('=',), default_section='__unused__')
    config.optionxform = str
    config.read_string(raw if raw.lstrip().startswith('[DEFAULT]') else '[DEFAULT]\n' + raw)
    config['DEFAULT']['RUN_USER'] = 'postgres'
    config['DEFAULT']['WORK_PATH'] = work
    for section in config.sections():
        if section == 'database':
            continue
        for key, value in config[section].items():
            if value.startswith(live + '/'):
                config[section][key] = work + value[len(live):]
            elif live in value:
                sys.exit(f'Unmapped production path in [{section}] {key}')
    config['server']['SSH_ROOT_PATH'] = work + '/.ssh'
    config['server']['OFFLINE_MODE'] = 'true'
    config.remove_section('database')
    config['database'] = database
    with open(f'{work}/{name}', 'w') as f:
        config.write(f)
build({'DB_TYPE': 'sqlite3', 'PATH': f'{work}/doctor.db'}, 'sqlite.ini')
build({'DB_TYPE': 'postgres', 'HOST': '/run/postgresql', 'NAME': f'{db}?role=forgejo', 'USER': 'postgres', 'SSL_MODE': 'disable'}, 'app.ini')
PY
chown -R postgres:postgres "$work"
log "private copies and configuration"

if [[ $mode == rehearsal ]]; then
  as_pg "$pgbin/dropdb" -h /run/postgresql -w --if-exists "$db"
  as_pg "$pgbin/createdb" -h /run/postgresql -w --owner=forgejo "$db"
else
  test "$(psql_db "$db" -At -c "SELECT count(*) FROM pg_tables WHERE schemaname NOT IN ('pg_catalog','information_schema')")" = 0
fi
test "$(psql_db "$db" -At -c "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")" = 0
log "database ready (empty)"

migrate=(systemd-run --wait --pipe --collect --quiet -p User=postgres -p PrivateNetwork=yes -p "WorkingDirectory=$work" -p RuntimeMaxSec=120 --setenv="PATH=$path" --setenv="HOME=$work" "$forgejo" --work-path "$work" --custom-path "$work/custom")
"${migrate[@]}" --config "$work/app.ini" migrate >"$work/migrate.log" 2>&1 || { cat "$work/migrate.log"; exit 1; }
tables=$(psql_db "$db" -At -c "SELECT count(*) FROM pg_tables WHERE schemaname='public'")
test "$tables" = 131
read -r idx_before con_before < <(psql_db "$db" -At -F ' ' -c "SELECT (SELECT count(*) FROM pg_indexes WHERE schemaname='public'), (SELECT count(*) FROM pg_constraint WHERE connamespace='public'::regnamespace)")
log "forgejo migrate created $tables tables"

psql_db "$db" -c 'TRUNCATE public.forgejo_migration, public.forgejo_sem_ver, public.forgejo_version, public.version'
cat >"$work/forgejo.load" <<EOF
LOAD DATABASE
  FROM sqlite://$work/load.db
  INTO postgresql://postgres@unix:/run/postgresql:5432/$db
  WITH data only, include no drop, no truncate, reset no sequences, on error stop, workers = 2, concurrency = 1, batch rows = 2000, batch size = 8 MB, prefetch rows = 2000, disable triggers
  EXCLUDING TABLE NAMES LIKE 'lost_and_found', 'sqlite_stat1'
;
EOF
for pattern in lost_and_found sqlite_stat1; do
  test "$(sqlite3 -readonly "file:$work/snapshot.db?immutable=1" "SELECT group_concat(name) FROM sqlite_schema WHERE type='table' AND name LIKE '$pattern'")" = "$pattern"
done
install -d -o postgres -g postgres -m 0700 "$work/pgloader"
chown postgres:postgres "$work/forgejo.load"
as_pg timeout 1200 "$(command -v pgloader)" --dynamic-space-size 6144 --on-error-stop --root-dir "$work/pgloader" --summary "$work/pgloader/summary.txt" "$work/forgejo.load" >"$work/pgloader/console.log" 2>&1 || { tail -40 "$work/pgloader/console.log"; exit 1; }
if grep -Eq '^(KABOOM|FATAL)|ERROR' "$work/pgloader/console.log"; then tail -40 "$work/pgloader/console.log"; exit 1; fi
log "pgloader data load"

psql_db "$db" -At <<'SQL' >"$work/setval.sql"
SELECT format('SELECT setval(%L, coalesce(max(%I), 0) + 1, false) FROM %I.%I',
              sn.nspname || '.' || s.relname, a.attname, tn.nspname, t.relname) || ';'
FROM pg_class s
JOIN pg_namespace sn ON sn.oid = s.relnamespace
JOIN pg_depend d ON d.objid = s.oid AND d.deptype IN ('a', 'i')
JOIN pg_class t ON t.oid = d.refobjid
JOIN pg_namespace tn ON tn.oid = t.relnamespace
JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = d.refobjsubid
WHERE s.relkind = 'S' AND tn.nspname = 'public'
ORDER BY t.relname
SQL
psql_db "$db" -f - <"$work/setval.sql" >/dev/null
sequences=$(wc -l <"$work/setval.sql")
echo "sequences reset: $sequences"
log "sequences reset"
read -r idx_after con_after < <(psql_db "$db" -At -F ' ' -c "SELECT (SELECT count(*) FROM pg_indexes WHERE schemaname='public'), (SELECT count(*) FROM pg_constraint WHERE connamespace='public'::regnamespace)")
test "$idx_before $con_before" = "$idx_after $con_after"
echo "indexes and constraints unchanged: $idx_after / $con_after"

python3 - "$work" "$db" "$pgbin" <<'PY'
import sqlite3, subprocess, sys
work, db, pgbin = sys.argv[1:]
def pg(sql):
    out = subprocess.run(['runuser', '-u', 'postgres', '--', f'{pgbin}/psql', '-X', '-A', '-t', '-q', '-w', '-h', '/run/postgresql', '-d', db, '-F', '\t', '-v', 'ON_ERROR_STOP=1', '-c', sql], check=True, capture_output=True, text=True).stdout
    return [line.split('\t') for line in out.splitlines()]
q = lambda x: '"' + x.replace('"', '""') + '"'
src = sqlite3.connect(f'file:{work}/snapshot.db?mode=ro&immutable=1', uri=True)
src_tables = {t for (t,) in src.execute("SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
assert 'lost_and_found' in src_tables
src_tables.discard('lost_and_found')
dst_tables = {t for (t,) in pg("SELECT tablename FROM pg_tables WHERE schemaname='public'")}
assert src_tables == dst_tables, (sorted(src_tables ^ dst_tables))
id_tables = {t for t, in pg("SELECT table_name FROM information_schema.columns WHERE table_schema='public' AND column_name='id' AND data_type IN ('integer','bigint','smallint')")}
allowed = {'action_run_job': (-2, -(292 + 298))}
differences = []
print(f'{"table":42} {"snapshot":>9} {"postgres":>9}  id-sum')
for table in sorted(src_tables):
    n_src = src.execute(f'SELECT count(*) FROM {q(table)}').fetchone()[0]
    n_dst = int(pg(f'SELECT count(*) FROM public.{q(table)}')[0][0])
    s_delta = 0
    if table in id_tables:
        s_src = src.execute(f'SELECT coalesce(sum(id),0) FROM {q(table)}').fetchone()[0]
        s_dst = int(pg(f'SELECT coalesce(sum(id),0) FROM public.{q(table)}')[0][0])
        s_delta = s_dst - s_src
    expected = allowed.get(table, (0, 0))
    ok = (n_dst - n_src, s_delta) == expected
    note = ('same' if (n_dst - n_src, s_delta) == (0, 0) else f'expected exclusion: rows {n_dst - n_src}, id sum {s_delta}') if ok else f'DIFF rows {n_dst - n_src}, id sum {s_delta}'
    if not ok:
        differences.append((table, n_src, n_dst, note))
    print(f'{table:42} {n_src:9d} {n_dst:9d}  {note}')
print(f'tables compared: {len(src_tables)}; unexpected differences: {len(differences)}; excluded by name: lost_and_found, sqlite_stat1 (not Forgejo tables); excluded by id: action_run_job 292, 298')
dangling = {
    'action_task rows pointing at job 292 or 298': 'SELECT count(*) FROM public.action_task WHERE job_id IN (292, 298)',
    'action_task rows whose job no longer exists': 'SELECT count(*) FROM public.action_task t WHERE NOT EXISTS (SELECT 1 FROM public.action_run_job j WHERE j.id = t.job_id)',
    'action_task_step rows whose task no longer exists': 'SELECT count(*) FROM public.action_task_step s WHERE NOT EXISTS (SELECT 1 FROM public.action_task t WHERE t.id = s.task_id)',
    'action_task_output rows whose task no longer exists': 'SELECT count(*) FROM public.action_task_output o WHERE NOT EXISTS (SELECT 1 FROM public.action_task t WHERE t.id = o.task_id)',
    'action_run_job rows whose run no longer exists': 'SELECT count(*) FROM public.action_run_job j WHERE NOT EXISTS (SELECT 1 FROM public.action_run r WHERE r.id = j.run_id)',
    'jobs left in runs 95 and 96': 'SELECT count(*) FROM public.action_run_job WHERE run_id IN (95, 96)',
}
baseline = {
    'action_run_job rows whose run no longer exists': src.execute('SELECT count(*) FROM action_run_job j WHERE NOT EXISTS (SELECT 1 FROM action_run r WHERE r.id = j.run_id)').fetchone()[0],
    'jobs left in runs 95 and 96': src.execute('SELECT count(*) FROM action_run_job WHERE run_id IN (95, 96)').fetchone()[0] - 2,
}
dangling_bad = []
for label, sql in dangling.items():
    n = int(pg(sql)[0][0])
    want = baseline.get(label, 0)
    print(f'dangling check: {label}: {n} (snapshot baseline {want})')
    if n != want:
        dangling_bad.append((label, n, want))
for row in pg("SELECT r.id, p.owner_name || '/' || p.name, r.workflow_id, r.title FROM public.action_run r JOIN public.repository p ON p.id = r.repo_id WHERE r.id IN (95, 96) ORDER BY r.id"):
    print('run', row)
differences += dangling_bad
bad = []
for seq, table, col in pg("""SELECT sn.nspname||'.'||s.relname, t.relname, a.attname FROM pg_class s JOIN pg_namespace sn ON sn.oid=s.relnamespace JOIN pg_depend d ON d.objid=s.oid AND d.deptype IN ('a','i') JOIN pg_class t ON t.oid=d.refobjid JOIN pg_attribute a ON a.attrelid=t.oid AND a.attnum=d.refobjsubid WHERE s.relkind='S' AND sn.nspname='public' ORDER BY t.relname"""):
    last, called = pg(f'SELECT last_value, is_called FROM {seq}')[0]
    nxt = int(last) + (1 if called == 't' else 0)
    mx = int(pg(f'SELECT coalesce(max({q(col)}),0) FROM public.{q(table)}')[0][0])
    if nxt <= mx:
        bad.append((table, nxt, mx))
print(f'sequences checked: {len(pg("SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relkind=$$S$$ AND n.nspname=$$public$$"))}; at or below max id: {len(bad)}')
if differences or bad:
    print('DIFFERENCES', differences, bad)
    sys.exit(1)
PY
log "row counts, id sums and sequences verified"
echo "CONVERSION COMPLETE in ${SECONDS}s"

doctor=(systemd-run --wait --pipe --collect --quiet -p User=postgres -p PrivateNetwork=yes -p "WorkingDirectory=$work" -p RuntimeMaxSec=1500 -p SupplementaryGroups=git -p "BindReadOnlyPaths=$live/data/packages:$work/data/packages" --setenv="PATH=$path" --setenv="HOME=$work" "$forgejo" --work-path "$work" --custom-path "$work/custom")
"${doctor[@]}" --config "$work/sqlite.ini" doctor check --all >"$work/doctor-sqlite.txt" 2>&1 || true
log "doctor against the SQLite copy"
"${doctor[@]}" --config "$work/app.ini" doctor check --all >"$work/doctor-postgres.txt" 2>&1 || true
log "doctor against PostgreSQL"
sed -E "s#$work#WORK#g" "$work/doctor-sqlite.txt" >"$work/doctor-sqlite.norm"
sed -E "s#$work#WORK#g" "$work/doctor-postgres.txt" >"$work/doctor-postgres.norm"
echo "---- doctor against PostgreSQL ----"
cat "$work/doctor-postgres.norm"
echo "---- difference from the SQLite baseline ----"
diff -u "$work/doctor-sqlite.norm" "$work/doctor-postgres.norm" && echo "no difference"
if [[ $mode == final ]]; then echo "Preserved: $ref/forgejo-pre-postgres-$stamp.sqlite3 and $ref/lost_and_found-$stamp.sql.zst"; fi
log "finished"
