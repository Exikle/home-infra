#!/usr/bin/env bash
set -euo pipefail

for target in 'artemis miroir-system miroir timeout 20m' 'frostlink observability gatus-sidecar force true'; do
    read -r cluster namespace name key value <<< "$target"
    rendered="$(mise run "//kube/clusters/$cluster:render-ks" "$namespace" "$name")"
    printf '%s\n' "$rendered" | NAME="$name" NS="$namespace" KEY="$key" VALUE="$value" yq -e '
        select(.kind == "HelmRelease" and .metadata.name == strenv(NAME)) |
        (.metadata.namespace == strenv(NS)) and
        (.metadata.annotations["kustomize.toolkit.fluxcd.io/prune"] != "disabled") and
        (.spec.driftDetection.mode == "enabled") and
        (.spec.install.strategy.name == "RetryOnFailure") and
        (.spec.rollback.cleanupOnFail == true) and
        (.spec.upgrade.remediation.retries == 2) and
        (.spec.driftDetection.ignore | any_c(.paths[0] == "/spec/replicas" and .target.kind == "(Deployment|StatefulSet)")) and
        (.spec.driftDetection.ignore | any_c(.paths[0] == "/spec/suspend" and .target.kind == "CronJob")) and
        (.spec.driftDetection.ignore | any_c(.paths[0] == "/webhooks" and .target.kind == "(MutatingWebhookConfiguration|ValidatingWebhookConfiguration)")) and
        ((.spec.upgrade[strenv(KEY)] | to_string) == strenv(VALUE))
    ' > /dev/null || { printf '%s/%s/%s: a Flux default or local setting is missing\n' "$cluster" "$namespace" "$name"; exit 1; }
    printf '%s/%s/%s: defaults and local upgrade settings retained\n' "$cluster" "$namespace" "$name"
done

# base hands the Flux defaults and the cluster variables to every app. These hold their own $, so they get no variables.
own_dollar='agentgateway agentgateway-crds cnpg-catalog-signed crowdsec fluent-bit talos-logs'
for cluster in artemis frostlink; do
    rendered="$(mise run "//kube/clusters/$cluster:render-ks" flux-system base)"
    got="$(printf '%s\n' "$rendered" | yq -N 'select(.kind == "Kustomization") |
        [.metadata.name, .spec.deletionPolicy, (.spec.retryInterval // "none"), (.spec.patches | length), (.spec.postBuild.substitute | [.CLUSTER // "none", .CLUSTER_DOMAIN // "none", .CLUSTER_POD_CIDR // "none"] | join(","))] | join(" ")' | sed '/^$/d')"
    all="$(yq '.data | [.CLUSTER, .CLUSTER_DOMAIN, .CLUSTER_POD_CIDR] | join(",")' "kube/clusters/$cluster/flux/cluster-vars.yaml")"
    count=0
    while read -r name policy retry patches variable; do
        want="$all"
        [[ " $own_dollar " != *" $name "* ]] || want=none,none,none
        [[ "$policy $retry $patches $variable" == "WaitForTermination 1m 1 $want" ]] \
            || { printf '%s/%s: wrong defaults or variables (an app with its own $ belongs in own_dollar): %s %s %s %s\n' "$cluster" "$name" "$policy" "$retry" "$patches" "$variable"; exit 1; }
        count=$((count + 1))
    done <<< "$got"
    (( count > 50 )) || { printf '%s: base renders only %s Kustomizations\n' "$cluster" "$count"; exit 1; }
    printf '%s/base: defaults and variables reach %s Kustomizations\n' "$cluster" "$count"
done

# A wrong claim name backs up a volume that does not exist. One app uses the default, one sets its own.
for target in 'artemis media thelounge config' 'frostlink fediverse apoci data'; do
    read -r cluster namespace name claim <<< "$target"
    mise run "//kube/clusters/$cluster:render-ks" "$namespace" "$name" \
        | CLAIM="$claim-$name-0" yq -e 'select(.kind == "SnapshotPolicy") | .spec.sources[0].pvc.name == strenv(CLAIM)' > /dev/null \
        || { printf '%s/%s/%s: the backup does not name the volume %s-%s-0\n' "$cluster" "$namespace" "$name" "$claim" "$name"; exit 1; }
done

# Removing an app must not delete its volume.
mise run //kube/clusters/frostlink:render-ks observability vm-single \
    | yq -e 'select(.kind == "PersistentVolumeClaim" and .metadata.name == "server-volume-victoria-metrics-server-0") | .metadata.annotations["kustomize.toolkit.fluxcd.io/prune"] == "disabled"' > /dev/null \
    || { echo 'frostlink/observability/vm-single: its PVC lost prune: disabled'; exit 1; }
