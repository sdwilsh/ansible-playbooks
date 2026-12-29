# forgejo-runners-restricted Overlay

This overlay runs the `container` worker of the `forgejo-runner` components of `marinatedconcrete/config`, under the `restricted` [Pod Security Standard](https://kubernetes.io/docs/concepts/security/pod-security-standards/).  It is the default worker for jobs that do not build or run containers, such as lint and test steps.  The component README explains the storage driver and the security settings.  This file gives only the choices of this site.

## Site Values

`kustomization.yml` generates the `forgejo-runner-site` ConfigMap, which gives the worker the address of the CI resolver.  The `forgejo-runner-registries-mirror` component merges the Docker Hub mirror into `registries.conf`.

This namespace uses the same CI-only resolver and Traefik entrypoint as `forgejo-runners-privileged`.  See the README of that overlay for the reasons.

## Worker Capacity

The worker shares its original three-job request budget across the sizes from `worker-container-sizes`.  Jobs that use `container` keep their original requests and limits through the [site-specific legacy profile](patches/set_workflow_resources.yml).  The Connection keeps a single label because the manager advertises the size labels from the Worker as capacity permits.

The worker can admit up to 12 jobs within 3 CPUs and 6 GiB of combined requests.  That allows 12 `container-xs` jobs, six `container-s` jobs or three legacy jobs.  Two `container-m` jobs would exceed the CPU budget.  Jobs cannot run on the control-plane nodes.
