#!/bin/sh
# ZED -> Alertmanager bridge for pantheon (Proxmox host, outside the cluster).
# Installed as multiple <class>-alertmanager.sh links; ZED sets ZEVENT_* in env.

[ -f "${ZED_ZEDLET_DIR}/zed.rc" ] && . "${ZED_ZEDLET_DIR}/zed.rc"

AM_URL="https://alertmanager.dcunha.io/api/v2/alerts"
HOST="$(hostname -s)"
POOL="${ZEVENT_POOL:-unknown}"
CLASS="${ZEVENT_SUBCLASS:-${ZEVENT_CLASS:-unknown}}"
VDEV="${ZEVENT_VDEV_PATH:-${ZEVENT_VDEV_GUID:-n/a}}"
VDEV_ID="${ZEVENT_VDEV_GUID:-$VDEV}"
STATE="${ZEVENT_VDEV_STATE_STR:-n/a}"

# Severity: device faults/removals are critical, completions are informational.
case "$CLASS" in
  statechange)
    case "$STATE" in
      FAULTED|DEGRADED|UNAVAIL|REMOVED) SEV="critical" ;;
      *) SEV="info" ;;
    esac
    ;;
  io|checksum|data)        SEV="critical" ;;
  scrub_finish|resilver_finish) SEV="info" ;;
  *)                        SEV="warning" ;;
esac

START="$(date -u +%Y-%m-%dT%H:%M:%S.000Z)"
# Hold the alert open for 24h so a fault stays visible rather than
# auto-resolving after Alertmanager's 5m resolve_timeout.
END="$(date -u -d '+24 hours' +%Y-%m-%dT%H:%M:%S.000Z)"

HEALTH="$(zpool list -H -o health "$POOL" 2>/dev/null || echo unknown)"

# ZED discards the output of a zedlet, so a failure goes to the journal.
fail() {
  logger -t zed-alertmanager -p daemon.err "could not send the $CLASS alert for pool $POOL: $1"
  exit 1
}

PAYLOAD="$(python3 -c '
import json, sys
sev, host, pool, event, state, vdev_id, vdev, health, start, end = sys.argv[1:]
print(json.dumps([{
    "labels": {
        "alertname": "ZFSEvent",
        "severity": sev,
        "instance": host,
        "job": "zed",
        "pool": pool,
        "event": event,
        "vdev_state": state,
        "vdev": vdev_id,
    },
    "annotations": {
        "summary": f"ZFS {event} on {host} pool {pool} (health: {health})",
        "description": f"vdev: {vdev} | state: {state} | pool health: {health}",
    },
    "startsAt": start,
    "endsAt": end,
}]))' "$SEV" "$HOST" "$POOL" "$CLASS" "$STATE" "$VDEV_ID" "$VDEV" "$HEALTH" "$START" "$END")" || fail "python3 could not build the JSON"

# The retries stay short, because ZED stops handling events while 16 zedlets run.
ERR="$(printf '%s' "$PAYLOAD" | curl -sS --fail --max-time 15 --retry 5 --retry-all-errors \
  --retry-max-time 30 -o /dev/null -X POST -H 'Content-Type: application/json' -d @- "$AM_URL" 2>&1)" || fail "$ERR"
