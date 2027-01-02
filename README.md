<div align="center">

<img src="assets/logo.svg" align="center" width="144px" height="144px"/>

### home-infra

_... where YAML is law, Renovate never sleeps, and 2am <br>is just debugging hours._

</div>

<div align="center">

[![Talos](https://kromgo.dcunha.io/badges/talos_version)](https://talos.dev)&nbsp;&nbsp;
[![Kubernetes](https://kromgo.dcunha.io/badges/kubernetes_version)](https://kubernetes.io)&nbsp;&nbsp;
[![Flux](https://kromgo.dcunha.io/badges/flux_version)](https://fluxcd.io)&nbsp;&nbsp;
[![Renovate](https://kromgo.dcunha.io/badges/renovate_status)](https://git.dcunha.io/exikle/home-infra)

[![Home-Internet](https://kromgo.dcunha.io/badges/core_ping)](https://status.dcunha.io)&nbsp;&nbsp;
[![Status-Page](https://kromgo.dcunha.io/badges/core_status_page)](https://status.dcunha.io)&nbsp;&nbsp;
[![Alertmanager](https://kromgo.dcunha.io/badges/core_heartbeat)](https://status.dcunha.io)

[![Age](https://kromgo.dcunha.io/badges/cluster_birth_age)](https://github.com/home-operations/kromgo)&nbsp;&nbsp;
[![Uptime](https://kromgo.dcunha.io/badges/cluster_uptime_age)](https://github.com/home-operations/kromgo)&nbsp;&nbsp;
[![Nodes](https://kromgo.dcunha.io/badges/cluster_node_count)](https://github.com/home-operations/kromgo)&nbsp;&nbsp;
[![Pods](https://kromgo.dcunha.io/badges/cluster_pod_count)](https://github.com/home-operations/kromgo)&nbsp;&nbsp;
[![CPU](https://kromgo.dcunha.io/badges/cluster_cpu_usage)](https://github.com/home-operations/kromgo)&nbsp;&nbsp;
[![Memory](https://kromgo.dcunha.io/badges/cluster_memory_usage)](https://github.com/home-operations/kromgo)&nbsp;&nbsp;
[![Alerts](https://kromgo.dcunha.io/badges/cluster_alert_count)](https://github.com/home-operations/kromgo)

</div>

---

## 📖 Overview

This repo holds my whole home infrastructure, managed through Git. Each Kubernetes cluster has
its own folder under `kube/clusters/`. The host configuration (Ansible) and the OpenTofu stacks
sit beside them.

Artemis is the homelab cluster. It runs [Talos Linux](https://www.talos.dev/) on three
bare-metal control planes and three workers (one with a discrete GPU). [Flux CD](https://fluxcd.io/)
reconciles it. When you push to main, the change appears in the cluster.

Frostlink is one Talos node on Oracle Cloud (Ampere A1, 4 OCPU, 24 GB, ca-toronto-1). It is the
public front door for [frostlink.dev](https://frostlink.dev) and the always-on host. Flux
reconciles it the same way. Its rebuild runbook is `.agents/references/oci-rebuild.md`.

Hestia is a NixOS host outside Kubernetes. It will run the home-automation stack, but today it
runs no apps. Its configuration is the flake in [`nix/`](nix/README.md). Comin (a tool that
applies a flake from Git) runs on the host and pulls that flake from `main`.

---

## 🗂️ Layout

```sh
📁 kube                    # Everything Flux deploys
├── 📁 apps                # One folder per app: base (shared) plus a folder per cluster that runs it
├── 📁 base                # Lists of the apps both clusters run
├── 📁 components          # Kustomize components
└── 📁 clusters
    ├── 📁 artemis
    │   ├── 📁 apps        # Lists of the apps only Artemis runs, one folder per namespace
    │   ├── 📁 flux        # Where Flux starts: it lists apps
    │   ├── 📁 talos
    │   │   ├── 📁 nodes       # Per-node machine config as Jinja2 templates
    │   │   └── 📁 schematics  # Image schematics: extensions and kernel args per node type
    │   └── 📁 bootstrap   # Rebuild the cluster from nothing (helmfile and seed resources)
    └── 📁 frostlink       # Same folders: apps, flux, talos (one node), bootstrap

📁 ansible                 # Host config for what is not in Kubernetes (see ansible/README.md)
📁 nix                     # NixOS flake for hosts outside Kubernetes (see nix/README.md)
📁 terraform               # OpenTofu stacks (see terraform/README.md)
```

CI builds one Flux artifact per cluster from the repo root. So Flux on a cluster sees only
`kube/apps/`, `kube/base/`, `kube/components/` and the `apps/` and `flux/` of its own cluster, without
the app folders of the other cluster. Hestia pulls `nix/` itself through comin. You run `talos/`, `ansible/` and `terraform/` by hand through
mise tasks.

---

## 🔩 Hardware

| Device                                        | Disk                                                                                                   | RAM        | Purpose                                                 |
| --------------------------------------------- | ------------------------------------------------------------------------------------------------------ | ---------- | ------------------------------------------------------- |
| 3× Lenovo M710q (`talos-cp-01/02/03`)         | 256GB NVMe MZVLW256HEHP (miroir nvme pool) + boot SATA SSD (cp-02/03 860 EVO 500GB, cp-01 860 QVO 1TB) | 16GB       | Kubernetes control plane                                |
| 2× Proxmox VM on `pantheon` (`talos-w-01/02`) | Virtualized                                                                                            | 32GB       | Kubernetes worker                                       |
| 1× Proxmox VM on `pantheon` (`talos-gpu-01`)  | Virtualized                                                                                            | 32GB       | Kubernetes GPU worker (ASRock Arc A380 6GB passthrough) |
| 1× HPE ML150 G9 (`pantheon`)                  | T-FORCE 1TB SSD                                                                                        | 192GB      | Proxmox virtualization host                             |
| 1× Supermicro (`atlas`)                       | 3× RAIDZ2 6-wide (~41TB usable)                                                                        | 94.3GB ECC | TrueNAS SCALE, NAS and media storage                    |
| 1× Gigabyte C246N-WU2 (`hestia`)              | 128GB SATA M.2 (btrfs)                                                                                 | 16GB       | NixOS host outside Kubernetes                           |

Every Kubernetes node runs Talos Linux. The details are in `.agents/references/hardware.md`,
which wins over this table.

---

## 🌐 Networking

| Device                  | Role                                                        |
| ----------------------- | ----------------------------------------------------------- |
| UniFi Cloud Gateway Max | WAN/NAT, L3 gateway, DHCP, BGP (FRR), DNS, UniFi controller |
| Mikrotik CRS309-1G-8S+  | L2 switch only, downstream of UCG-Max on VLAN 1099 (LAB)    |
| UniFi US-48 PoE 500W    | L2 switch (upstream: UCG-Max)                               |
| UniFi US-16 PoE 150W    | L2 switch (upstream: US-48)                                 |

---

## 🙏 Acknowledgments

Thanks to these people and projects for their work and shared knowledge:

- [onedr0p/home-ops](https://github.com/onedr0p/home-ops)
- [bjw-s-labs/home-ops](https://github.com/bjw-s-labs/home-ops)
- [joryirving/home-ops](https://github.com/joryirving/home-ops)
- [hbjydev/ops](https://github.com/hbjydev/ops), the reference for the multi-cluster `kube/clusters/` layout
- [Christian Lempa](https://www.youtube.com/@christianlempa)
- [TechnoTim](https://www.youtube.com/@TechnoTim)
- [Home Operations](https://discord.gg/home-operations) Discord community

---

## 📄 License

This repository is available under the WTFPL License. See [LICENSE](./LICENSE) for details.
