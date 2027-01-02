# Checklist: Directory Structure

Mark each item PASS, FAIL, or N/A. `<cluster>` is `artemis` or `frostlink`.

| #   | Check                                                                                                                                                                                                              | Result |
| --- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------ |
| S1  | `kube/apps/<namespace>/<app>/` holds `ks.yaml` (in each cluster folder instead if the clusters need different ones), a folder for each cluster that runs the app, and `base/` only if the clusters share something |        |
| S2  | Every cluster folder, and every part folder in it, has a `kustomization.yaml`                                                                                                                                      |        |
| S3  | No `ocirepository.yaml`, because the chart is inline in `helmrelease.yaml`.                                                                                                                                        |        |
| S4  | `helmrelease.yaml` is in `base/` if the clusters share it, else in the cluster folder (or in the part folder there)                                                                                                |        |
| S5  | `ks.yaml` is listed in `kube/clusters/<cluster>/apps/<namespace>/kustomization.yaml` of each cluster that runs the app                                                                                             |        |
| S6  | No standalone `HTTPRoute` files. Routes are defined in the HelmRelease values                                                                                                                                      |        |
