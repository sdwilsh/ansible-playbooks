# forgejo-runners-restricted Overlay

Runs CI jobs that don't need to build or run nested containers — lint, test, and similar steps — as a single `container` worker under the `restricted` [pod security standard](https://kubernetes.io/docs/concepts/security/pod-security-standards/). No elevated capabilities, `runAsNonRoot: true`, UID/GID ranges start at `1`. This is the default worker for anything that doesn't specifically need `forgejo-runners-privileged`.

## Storage Driver Stays `vfs`

The `forgejo-runner/base` component of `marinatedconcrete/config` supplies `registries.conf` and `storage.conf`.  They are shared with `forgejo-runners-privileged`, but this namespace does **not** override `storage.conf` to `driver = "overlay"`. Overlay mounts need `CAP_SYS_ADMIN`, which this namespace never grants, so the overlay driver would fail here.  `vfs` uses more space, which is acceptable because these jobs do not build images.

## Site Values and the Same DNS/NetworkPolicy Containment as Privileged

`kustomization.yml` generates the `forgejo-runner-site` ConfigMap, which gives the worker component the address of the CI resolver.  The `forgejo-runner-registries-mirror` component merges the Docker Hub mirror into `registries.conf`.

This namespace uses the same CI-only DNS resolver and Traefik entrypoint design as `forgejo-runners-privileged`.  See the README of that overlay for the reasons. `connection-manager` keeps broad Traefik access; `workflow-job` is confined to the `websecure-ci` entrypoint.
