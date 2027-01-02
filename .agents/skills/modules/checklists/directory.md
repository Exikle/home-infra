# Checklist: Directory Structure

Mark each item PASS, FAIL, or N/A. `<cluster>` is `artemis` or `frostlink`.

| #   | Check                                                                                                                                                                 | Result |
| --- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------ |
| S1  | `kube/apps/<namespace>/<app>/` holds `ks.yaml`, a folder for each cluster that runs the app, and `base/` only if the clusters share something                         |        |
| S2  | Every cluster folder, and every part folder in it, has a `kustomization.yaml`                                                                                         |        |
| S3  | No `ocirepository.yaml`, because the chart is inline in `helmrelease.yaml`.                                                                                           |        |
| S4  | `helmrelease.yaml` exists in `base/` if both clusters run the app, else in the cluster folder                                                                         |        |
| S5  | `ks.yaml` is listed in `kube/base/<namespace>/kustomization.yaml` if both clusters run the app, else in `kube/clusters/<cluster>/apps/<namespace>/kustomization.yaml` |        |
| S6  | No standalone `HTTPRoute` files. Routes are defined in the HelmRelease values                                                                                         |        |
