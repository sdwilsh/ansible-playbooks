# devcontainers Overlay

This overlay deploys one drop-pod instance.  Agents clone each repository of its allowlist into
that instance.
The image, the `kustomization/base` component, and the `kustomization/monitoring` component come
from [sdwilsh/drop-pod](https://code.tswn.us/sdwilsh/drop-pod).  Its `kustomization/README.md`
lists the cluster requirements and describes the dind sidecar.

## Layout

- `drop-pod/` is the instance.  It includes the remote drop-pod base and `site/`, and sets an
  instance label and the instance settings: the allowed repositories and features, the jj
  identity, and the resource limits.
- `site/` is a component that adds the settings of this cluster to an instance:
  - the `hogs.tswn.us/*` labels that the NetworkPolicy components select
  - `priorityClassName: application-infra`
  - the `longhorn-ephemeral-ssd` storage class on the workspace claim template and the scratch volume
  - the dockerhub-proxy registry mirror in `daemon.json`
- `kustomization.yml` adds the namespace, the NetworkPolicy objects, and the remote monitoring
  component, and sets the image tag and digest.

## Updating drop-pod

The remote components and the image come from the same drop-pod commit.  To update, set the full
commit sha in the `ref` of the two remote URLs, in `kustomization.yml` and in `drop-pod/`.
Then set the image tag to the same sha, and the digest to the digest of that image.

`just drop-pod-fetch` copies a server copy (an export bundle or a file) out of a running instance.
