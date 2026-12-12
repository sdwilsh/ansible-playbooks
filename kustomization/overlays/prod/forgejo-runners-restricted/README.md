# forgejo-runners-restricted Overlay

This overlay runs the `container` worker of the `forgejo-runner` components of `marinatedconcrete/config`, under the `restricted` [Pod Security Standard](https://kubernetes.io/docs/concepts/security/pod-security-standards/).  It is the default worker for jobs that do not build or run containers, such as lint and test steps.  The component README explains the storage driver and the security settings.  This file gives only the choices of this site.

## Site Values

`kustomization.yml` generates the `forgejo-runner-site` ConfigMap, which gives the worker the address of the CI resolver.  The `forgejo-runner-registries-mirror` component merges the Docker Hub mirror into `registries.conf`.

This namespace uses the same CI-only resolver and Traefik entrypoint as `forgejo-runners-privileged`.  See the README of that overlay for the reasons.
