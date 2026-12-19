# Atuin

atuin is the shell history sync server, `default/atuin` at `atuin.dcunha.io`. It moved from
Frostlink on 2026-11-17 with a `pg_dump` and `pg_restore` of its database.

- `ATUIN_OPEN_REGISTRATION` must stay `"false"`. atuin is public on `edge-gateway`, so open
  registration lets anyone make an account. Set it to `"true"` only while you run
  `atuin register`, then set it back.
- `/config` must be writable (an `emptyDir`), even with an external database. atuin writes a
  default `server.toml` at each start and stops if it cannot. With `readOnlyRootFilesystem`, `/tmp`
  is an `emptyDir` too. There is no PVC. The history lives in the shared Postgres, so the CNPG
  backups cover it. See [Postgres and Dragonfly](postgres-dragonfly.md).
- Port `8888` is the default of atuin. Port 80 needs Kubernetes to lower
  `net.ipv4.ip_unprivileged_port_start` for a uid-1000 container with all capabilities dropped.
- The clients sync over the internet, so CrowdSec exempts the host from the bot challenge
  (`crowdsec.md`).
