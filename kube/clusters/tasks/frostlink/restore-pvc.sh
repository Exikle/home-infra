#!/usr/bin/env bash
#MISE description="Restore a PVC from its latest kopiur snapshot (DESTRUCTIVE, deletes the PVC; offset 0 = latest)"
#MISE confirm={ message = "Delete PVC {{ usage.ns }}/{{ usage.claim }} and restore it from snapshot offset {{ usage.offset }}?", default = "no" }
#USAGE arg "<ns>" help="Namespace of the app"
#USAGE arg "<ks>" help="Name of the Flux Kustomization that owns the PVC"
#USAGE arg "<claim>" help="Name of the PVC"
#USAGE arg "[offset]" default="0" help="Snapshot offset, 0 = latest"
set -euo pipefail
: "${usage_ns:?}" "${usage_ks:?}" "${usage_claim:?}" "${usage_offset:?}"
# Why each step is here: .agents/references/openebs-zfs.md § Restore.

kc() { kubectl --context "$KUBE_CONTEXT" "$@"; }
PVC="$usage_claim"
NS="$usage_ns"

if ! kc -n "$NS" get pvc "$PVC" >/dev/null 2>&1; then
    mise run //:log fatal "no such PVC" ns "$NS" claim "$PVC"
fi
# A claim-template PVC is <template>-<app>-0, and its Restore is named after the app.
RESTORE=$(kc -n "$NS" get pvc "$PVC" -o jsonpath='{.spec.dataSourceRef.name}')
[[ -n "$RESTORE" ]] || mise run //:log fatal "the PVC has no kopiur dataSourceRef" claim "$PVC"

WORKLOADS=$(kc -n "$NS" get deploy,sts -o json \
    | jq -r --arg c "$PVC" '.items[] | . as $w
        | select(([$w.spec.template.spec.volumes[]? | select(.persistentVolumeClaim.claimName == $c)] | length > 0)
            or ([$w.spec.volumeClaimTemplates[]?.metadata.name as $t
                | select($c | test("^" + $t + "-" + $w.metadata.name + "-[0-9]+$"))] | length > 0))
        | "\(.kind | ascii_downcase)/\(.metadata.name)=\(.spec.replicas)"')

if [[ -z "$WORKLOADS" ]]; then
    mise run //:log warn "no workload mounts this claim; one is required to drive the populator" claim "$PVC"
fi

SUSPENDED=0
resume_ks() {
    if [[ "$SUSPENDED" == "1" ]]; then
        if flux --context "$KUBE_CONTEXT" -n "$NS" resume kustomization "$usage_ks"; then
            SUSPENDED=0
        else
            mise run //:log error "could not resume the Kustomization - resume it by hand" ks "$usage_ks"
        fi
    fi
}
if [[ "$usage_offset" != "0" ]]; then
    RESTORE_JSON=$(kc -n "$NS" get restore "$RESTORE" -o json) \
        || mise run //:log fatal "no Restore CR to copy the spec from" restore "$RESTORE"
    PVC_JSON=$(kc -n "$NS" get pvc "$PVC" -o json)
    trap resume_ks EXIT
    # Flux must not recreate the Restore or the PVC with offset 0 while this task does it.
    SUSPENDED=1
    flux --context "$KUBE_CONTEXT" -n "$NS" suspend kustomization "$usage_ks"
fi

PV=$(kc -n "$NS" get pvc "$PVC" -o jsonpath='{.spec.volumeName}')
mise run //:log info "retaining old volume as a safety net" pv "$PV"
kc patch pv "$PV" -p '{"spec":{"persistentVolumeReclaimPolicy":"Retain"}}'

for w in $WORKLOADS; do
    mise run //:log info "scaling down" workload "${w%%=*}"
    kc -n "$NS" scale "${w%%=*}" --replicas=0
done
# Scoped to pods actually mounting the claim - a namespace-wide wait would
# block on every unrelated app in the namespace.
for _ in $(seq 1 120); do
    USING=$(kc -n "$NS" get pods -o json \
        | jq --arg c "$PVC" '[.items[]
            | select([.spec.volumes[]? | select(.persistentVolumeClaim.claimName == $c)] | length > 0)]
            | length')
    [[ "$USING" == "0" ]] && break
    sleep 5
done

mise run //:log info "deleting PVC and stale Restore CR" claim "$PVC"
kc -n "$NS" delete pvc "$PVC" --timeout=5m
kc -n "$NS" delete restore "$RESTORE" --ignore-not-found --timeout=5m

if [[ "$usage_offset" != "0" ]]; then
    # Offset above 0: create the Restore and the PVC here while Flux is suspended, and wait for the pin.
    NEW_RESTORE=$(jq -c --argjson o "$usage_offset" '
        del(.status, .metadata.uid, .metadata.resourceVersion, .metadata.creationTimestamp,
            .metadata.generation, .metadata.managedFields)
        | .spec.source.fromPolicy.offset = $o' <<<"$RESTORE_JSON")
    NEW_PVC=$(jq -c '
        del(.status, .metadata.uid, .metadata.resourceVersion, .metadata.creationTimestamp,
            .metadata.managedFields, .metadata.finalizers, .metadata.deletionTimestamp,
            .metadata.deletionGracePeriodSeconds, .spec.volumeName)
        | .metadata.annotations |= (with_entries(select(.key
            | (startswith("pv.kubernetes.io/") or startswith("volume.kubernetes.io/")
               or startswith("volume.beta.kubernetes.io/")) | not)) | if . == {} then null else . end)
        | del(.. | nulls)' <<<"$PVC_JSON")
    mise run //:log info "creating the Restore with the older snapshot offset" offset "$usage_offset"
    kc -n "$NS" create -f - <<<"$NEW_RESTORE"
    mise run //:log info "creating the PVC while the Kustomization is suspended" claim "$PVC"
    kc -n "$NS" create -f - <<<"$NEW_PVC"

    # Kopiur pins the snapshot when the PVC first claims the Restore. Wait for it with Flux still suspended.
    PINNED_AT=""
    for _ in $(seq 1 60); do
        PINNED_AT=$(kc -n "$NS" get restore "$RESTORE" -o json \
            | jq -r --arg c "$PVC" '.status.claims[$c].resolved.pinnedAt // empty')
        [[ -n "$PINNED_AT" ]] && break
        sleep 5
    done
    if [[ -z "$PINNED_AT" ]]; then
        mise run //:log fatal "the Restore did not pin within 5m of the PVC claim, Flux is resumed on exit" restore "$RESTORE"
    fi
    mise run //:log info "pinned before any pod was scheduled" pinnedAt "$PINNED_AT"
    PIN_POLICY=$(jq -r '.spec.source.fromPolicy.name' <<<"$NEW_RESTORE")
    PIN_WANTED=$(kc -n "$NS" get snapshot -o json \
        | jq -r --arg p "$PIN_POLICY" --argjson o "$usage_offset" '[.items[]
            | select(.spec.policyRef.name == $p and .status.phase == "Succeeded")]
            | sort_by(.metadata.creationTimestamp) | reverse
            | .[$o].status.snapshot.kopiaSnapshotID // empty')
    PIN_GOT=$(kc -n "$NS" get restore "$RESTORE" -o json \
        | jq -r --arg c "$PVC" '.status.claims[$c].resolved.kopiaSnapshotID // empty')
    if [[ -z "$PIN_WANTED" || "$PIN_GOT" != "$PIN_WANTED" ]]; then
        mise run //:log error "pinned snapshot is not the one at this offset" pinned "$PIN_GOT" wanted "$PIN_WANTED"
        mise run //:log fatal "old data is still on the retained PV" pv "$PV"
    fi
    mise run //:log info "pinned snapshot matches the offset" snapshot "$PIN_GOT"
    resume_ks
else
    # Flux recreates the Restore (and a component-made PVC). A StatefulSet recreates its own claim on scale-up.
    flux --context "$KUBE_CONTEXT" -n "$NS" reconcile kustomization "$usage_ks"
fi
kc -n "$NS" wait restore "$RESTORE" --for=create --timeout=5m

# WaitForFirstConsumer: scaling back up is what actually starts the restore.
for w in $WORKLOADS; do
    mise run //:log info "scaling up to drive the populator" workload "${w%%=*}" replicas "${w##*=}"
    kc -n "$NS" scale "${w%%=*}" --replicas="${w##*=}"
done
kc -n "$NS" wait pvc "$PVC" --for=create --timeout=5m

kc -n "$NS" wait pvc "$PVC" --for=jsonpath='{.status.phase}'=Bound --timeout=60m

# The failure this whole task exists to catch: a "successful" empty restore.
RESOLVED=$(kc -n "$NS" get restore "$RESTORE" -o json \
    | jq -c --arg c "$PVC" '.status.claims[$c].resolved // {}')
RESOLUTION=$(jq -r '.resolution // ""' <<<"$RESOLVED")
RESOLVED_ID=$(jq -r '.kopiaSnapshotID // ""' <<<"$RESOLVED")
if [[ "$RESOLUTION" != "Snapshot" ]]; then
    mise run //:log error "restore did NOT come from a snapshot - the volume is EMPTY" resolution "$RESOLUTION"
    mise run //:log fatal "old data is still on the retained PV" pv "$PV"
fi

POLICY=$(kc -n "$NS" get restore "$RESTORE" -o jsonpath='{.spec.source.fromPolicy.name}')
SNAPSHOT_IDS=$(kc -n "$NS" get snapshot -o json \
    | jq -r --arg p "$POLICY" '[.items[]
        | select(.spec.policyRef.name == $p and .status.phase == "Succeeded")]
        | sort_by(.metadata.creationTimestamp) | reverse
        | .[].status.snapshot.kopiaSnapshotID')
LATEST_ID=$(sed -n '1p' <<<"$SNAPSHOT_IDS")
WANTED_ID=$(sed -n "$((usage_offset + 1))p" <<<"$SNAPSHOT_IDS")
if [[ -z "$WANTED_ID" ]]; then
    mise run //:log error "no Succeeded snapshot at this offset" policy "$POLICY" offset "$usage_offset"
    mise run //:log fatal "old data is still on the retained PV" pv "$PV"
fi
if [[ "$usage_offset" != "0" && "$RESOLVED_ID" == "$LATEST_ID" ]]; then
    mise run //:log error "offset was $usage_offset but the restore used the LATEST snapshot" snapshot "$RESOLVED_ID"
    mise run //:log fatal "old data is still on the retained PV" pv "$PV"
fi
if [[ "$RESOLVED_ID" != "$WANTED_ID" ]]; then
    mise run //:log error "restore used a different snapshot than the offset names" used "$RESOLVED_ID" wanted "$WANTED_ID"
    mise run //:log fatal "old data is still on the retained PV" pv "$PV"
fi

for w in $WORKLOADS; do
    kc -n "$NS" rollout status "${w%%=*}" --timeout=15m
done
mise run //:log info "restore complete" claim "$PVC" resolution "$RESOLUTION"
# Printed rather than passed to the log task: gum parses a leading --flag inside
# a value as its own flag and exits non-zero.
mise run //:log warn "old volume retained - reclaim it once the data checks out" pv "$PV"
printf '  mise run --yes //kube/clusters/frostlink:reclaim-pv %s\n' "$PV"
