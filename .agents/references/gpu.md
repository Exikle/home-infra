# GPU — home-infra

Artemis uses DRA (Dynamic Resource Allocation) to assign GPUs to pods through claims.

## Hardware and what each GPU reports

| Node                | GPU                          | PCI ID   | DRA `model` / `family`  | `gpu-tier` |
| ------------------- | ---------------------------- | -------- | ----------------------- | ---------- |
| `talos-gpu-01`      | Arc A380 (VFIO from Proxmox) | `0x56a5` | `A380` / `Arc A-Series` | `arc`      |
| `talos-cp-01/02/03` | HD 530 (M710q, Skylake)      | `0x1912` | `Unknown` / `Unknown`   | `gen9`     |
| `talos-w-01/02`     | none (Proxmox VMs)           | —        | —                       | _unset_    |

Only the Arc reports a model name. The HD 530 GPUs report `Unknown` for both `model` and `family`.
To select an HD 530, match on `pciId`. Before you write a selector, read the live values:

```sh
kubectl get resourceslices -o json | jq '.items[].spec.devices[].attributes'
```

## GPU allocation

`intel-gpu-resource-driver` serves both GPU models through DRA. `silo` uses the Arc A380, with one
consumer at a time. Frigate uses the HD 530 GPUs on the control-plane nodes.

Frigate gets its GPU through DRA. Its HelmRelease sets the node selector
`node.kubernetes.io/gpu-tier: gen9`, so it can run on any of the three control-plane nodes. Its
`ResourceClaimTemplate`, `frigate-igpu`, selects the HD 530 with
`device.attributes["gpu.intel.com"].pciId == "0x1912"`. Each Frigate pod gets its own claim
from that template. To see the node it runs on now, run
`kubectl get pod -n home-automation frigate-0 -o wide`.

## Node affinity keys

Key on `node.kubernetes.io/gpu-tier`. Never key on `extensions.talos.dev/i915`.
`instructions/cluster-conventions.md` § GPU Workloads is the home for that rule, and it wins.
Each node declares its tier in `kube/clusters/artemis/talos/nodes/*.yaml.j2` under
`KubeNodeConfig.labels`. The label is absent on nodes with no GPU. The `i915` label means only
that the extension is installed, and every schematic carries it. It also stops matching if a
card moves to `xe`, which is a separate extension with a different label.

## Claims

A `ResourceClaimTemplate` creates a new claim for each pod. Two pods that must share one
physical GPU deadlock, because the second pod never schedules. If two pods in one namespace must
share a GPU, write a plain `ResourceClaim` instead. Up to 256 pods can reserve one claim.

`ResourceClaimTemplate.spec` is immutable. If you change a selector, the apply fails with
`field is immutable`, and Flux does not recreate the object on its own. Delete the template and
apply again:

```sh
kubectl delete resourceclaimtemplate -n <ns> <name>
mise run //kube/clusters/artemis:apply-ks <ns> <app>
```

CEL selectors work. silo (and Jellyfin before it) pins the Arc with
`device.attributes["gpu.intel.com"].model == "A380"` and allocates correctly. Test a new
selector against a real allocation. Do not assume that it works. For the driver version, run
`grep -B1 'url: oci' kube/clusters/artemis/apps/kube-system/intel-gpu-resource-driver/app/helmrelease.yaml`.

`memory` reports `0` on every device, including the Arc. So placement that accounts for VRAM is
not available. A workload that overcommits VRAM fails at runtime, not at scheduling.

Do not request `gpu.intel.com/i915`. `intel-device-plugin` was removed (`967a7d0f9`), so no node
advertises that resource. A pod that requests it stays Pending forever.

## drm-exporter

drm-exporter gives per-node metrics for every GPU: engine utilization, memory, frequency, power
and temperature. The metrics carry labels for the PCI slot and the node.

Two Talos-specific settings are both load-bearing:

- `SYS_RAWIO` is dropped, and only `PERFMON` remains. `SYS_RAWIO` reads MSRs, and Talos ships
  no `msr` module (`siderolabs/extensions#620`). Keeping it gains nothing. Dropping it costs the
  Intel iGPU package temperature and nothing else. Engine utilization, memory, frequency and
  power all come from the perf PMU and sysfs.
- The `observability` namespace carries `resource.kubernetes.io/admin-access: "true"`. The
  exporter claims GPUs through an admin-access _monitor_ claim. That claim gives read-only
  visibility of every device on the node and does not count as consumed. So it never takes the
  Arc from a workload. Without the namespace label, the apiserver rejects the claim.

The exporter runs only on nodes with the `gpu-tier` label.

## The Arc has no Resizable BAR, and nothing available fixes it

The BIOS of `pantheon` (HPE ML150 G9) has no ReBAR or Above-4G option. So the A380 runs with a
256MB VRAM aperture in front of 6GB of memory. Measured on the live card:

```text
BAR0  0xc0000000-0xc0ffffff        →  16MB  (registers)
BAR2  0x380000000000-0x38000fffffff → 256MB  (VRAM aperture)
resource2_resize = 0x100           → 256MB is the only size offered
```

`drm_memory_total_bytes` still reports the full `5.94Gi` of vram. The driver sees all of it. The
cap is on how much the host can map at one time.

The effect on each workload:

- Media transcode costs about 10%. The Jellyfin docs give that penalty. They say that ReBAR is
  _mandatory_ only on Arc B-series, and a recommendation on A-series. QuickSync is a
  fixed-function engine that streams data through and never needs a large host-visible window.
  For that reason the card works well here. The Arc must keep this workload.
- Graphics and gaming degrade badly. This is well documented. Most published "Arc needs ReBAR"
  benchmarks come from this case.
- Compute is not tested here. Expect lower host-to-device transfer throughput. Nobody has
  verified a stronger claim for oneAPI/Level Zero on this card. Running a small model on it is
  a cheaper test than acting on an assumption either way.

## Arc A380 on bare metal

Today the `i915` extension of Talos enumerates the card from inside a Proxmox VM, and the card
reports a correct model string. If you move it to bare metal, you remove the passthrough layer
and add no driver problem. `kube/clusters/artemis/talos/schematics/gpu.yaml` already carries
`i915.force_probe=*`, `intel_iommu=on` and `iommu=pt`.

Two things do not transfer from upstream repos:

1. Intel GVT-g is mediated passthrough of an _integrated_ GPU. It cannot slice a discrete card,
   and ours is already full VFIO.
2. No public home-ops repo runs a discrete Arc on bare-metal Talos. So no reference
   configuration exists for it.

## `xe` vs `i915`

Only the Arc is a candidate for `xe`. The HD 530 stays on `i915`.

`siderolabs/i915` and `siderolabs/xe` are separate extensions that ship one module each. To
adopt `xe`, you add an extension. You do not swap one, because the iGPU nodes still need `i915`.
While the Arc works on `i915`, there is no reason to do it.
