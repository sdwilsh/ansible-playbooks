# forgejo-runners-restricted Overlay

This overlay runs the `container` worker of the `forgejo-runner` components of `marinatedconcrete/config`, under the `restricted` [Pod Security Standard](https://kubernetes.io/docs/concepts/security/pod-security-standards/).  It is the default worker for jobs that do not build or run containers, such as lint and test steps.  The component README explains the storage driver and the security settings.  This file gives only the choices of this site.

## Site Values

`kustomization.yml` generates the `forgejo-runner-site` ConfigMap, which gives the worker the address of the CI resolver.  The `forgejo-runner-registries-mirror` component merges the Docker Hub mirror into `registries.conf`.

This namespace uses the same CI-only resolver and Traefik entrypoint as `forgejo-runners-privileged`.  See the README of that overlay for the reasons.

## Worker Capacity

The Connection keeps the `container` label so older workflows can still run.  The [worker configuration](patches/set_workflow_resources.yml) maps it to `container-l`, the largest shared size.  The manager advertises the size labels from `worker-container-sizes` as capacity permits.

The worker can admit up to 12 jobs within 3 CPUs and 6 GiB of combined requests.  One large job leaves room for two small jobs or four extra-small jobs.  Jobs cannot run on the control-plane nodes.
