# Checklist: Directory Structure

Mark each item PASS, FAIL, or N/A. `<cluster>` is `artemis` or `frostlink`.

| #   | Check                                                                                                                                                                          | Result |
| --- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------ |
| S1  | `ks.yaml` exists at `kube/clusters/<cluster>/apps/<namespace>/<app>/ks.yaml`, or for a shared app at `kube/base/<namespace>/<app>/ks.yaml`                                     |        |
| S2  | `app/kustomization.yaml` exists                                                                                                                                                |        |
| S3  | No `app/ocirepository.yaml`, because the chart is inline in `app/helmrelease.yaml`.                                                                                            |        |
| S4  | `app/helmrelease.yaml` exists                                                                                                                                                  |        |
| S5  | `<app>/ks.yaml` is listed in the resources of `kube/clusters/<cluster>/apps/<namespace>/kustomization.yaml`, or for a shared app in `kube/base/<namespace>/kustomization.yaml` |        |
| S6  | No standalone `HTTPRoute` files. Routes are defined in the HelmRelease values                                                                                                  |        |
