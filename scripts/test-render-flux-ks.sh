#!/usr/bin/env bash
set -euo pipefail

for target in 'artemis miroir-system miroir timeout 20m' 'frostlink observability gatus-sidecar force true'; do
    read -r cluster namespace name key value <<< "$target"
    rendered="$(mise run "//kube/clusters/$cluster:render-ks" "$namespace" "$name")"
    printf '%s\n' "$rendered" | NAME="$name" NS="$namespace" KEY="$key" VALUE="$value" yq -e '
        select(.kind == "HelmRelease" and .metadata.name == strenv(NAME)) |
        (.metadata.namespace == strenv(NS)) and
        (.metadata.annotations["kustomize.toolkit.fluxcd.io/prune"] == "disabled") and
        (.spec.driftDetection.mode == "enabled") and
        (.spec.install.strategy.name == "RetryOnFailure") and
        (.spec.rollback.cleanupOnFail == true) and
        (.spec.upgrade.remediation.retries == 2) and
        ((.spec.upgrade[strenv(KEY)] | to_string) == strenv(VALUE))
    ' > /dev/null
    printf '%s/%s/%s: defaults and local upgrade settings retained\n' "$cluster" "$namespace" "$name"
done
