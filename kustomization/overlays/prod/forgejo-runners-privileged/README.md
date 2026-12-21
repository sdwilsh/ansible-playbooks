# forgejo-runners-privileged Overlay

This overlay runs the `docker` and `buildah` workers of the `forgejo-runner` components of `marinatedconcrete/config`.  Both workers run attacker-controlled code: anything that the `.forgejo/workflows/*.yml` of a PR defines.  The component READMEs explain the isolation of each worker, the storage driver, the CPU requests, and `maxCapacity`.  This file gives only the choices of this site.

## Docker Hub Mirror

The `forgejo-runner-docker-daemon-mirror` and `forgejo-runner-registries-mirror` components merge the Docker Hub mirror into `daemon.json` and `registries.conf`.

## Scratch Volumes

`scratchStorageClassName` is `longhorn-ephemeral-ssd`, with one replica on the SSD-tagged disks.  This keeps CI writes off the system NVMe of the node.  The patches in `patches/` add the Longhorn recurring-job labels to the scratch volumes, because the backup groups of this cluster use them.

## Worker Capacity

The `docker` and `buildah` workers each have `maxCapacity` `3`.  A docker job reserves 510m of CPU and 1792 MiB of memory, including the Kata Pod overhead.  A buildah job reserves 1 CPU and 6 GiB of memory.  Three jobs of each fit on the eligible nodes, `worker01`, `worker02`, and `worker03`, with room to spare.

## DNS and NetworkPolicy

`dnsServer` is the `ClusterIP` of `forgejo-runner-dns`, `172.17.0.22`.  It is pinned in `172.17.0.0/24`, the low band of the Service range that Kubernetes keeps for static addresses.  That resolver gives `code.tswn.us` and `ephemeral-container-registry.hogs.tswn.us` the Traefik `ClusterIP` `172.17.255.250`, which is pinned in the `172.17.255.0/24` static-IP block.  That address serves only the `websecure-ci` entrypoint, which has routers for Forgejo and ttl.sh only.  A job Pod that sends any Host header cannot reach another internal service behind Traefik.

The `connection-manager` Pods do not run attacker-controlled code.  They use the cluster DNS and the general `websecure` entrypoint.  A policy as narrow as the `workflow-job` policy broke task reporting, because their DNS does not go through the CI-only resolver.
