# forgejo-runners-privileged Overlay

Runs CI jobs that need to build/run containers: `docker` (docker-in-docker) and `buildah` (rootless-ish image builds). Both workers execute **attacker-controlled code** — anything a PR's `.forgejo/workflows/*.yml` defines — so isolation between this namespace and the rest of the cluster is the main design concern below.

## Two Workers, Two Isolation Strategies

The `forgejo-runner/worker-buildah` and `forgejo-runner/worker-docker` components of `marinatedconcrete/config` define both workers.  The `forgejo-runner-docker-daemon-mirror` and `forgejo-runner-registries-mirror` components merge the Docker Hub mirror into `daemon.json` and `registries.conf`.

`docker` runs fully `privileged: true` (dind needs it), contained entirely by `runtimeClassName: kata-qemu-runtime-rs` — a kernel escape here still means guest-VM compromise, not host compromise.

`buildah` does not run in Kata.  It runs rootful with `hostUsers: false` (unprivileged-userns UID remap) and a narrow, explicit capability set including `SYS_ADMIN`/`SYS_CHROOT`.  This is the smallest set that lets buildah build images.  We accept a risk here on purpose.  `SYS_ADMIN` in a user namespace has a history of CVEs, and it is the sharpest edge in this namespace.

## Storage Driver: `vfs`

`buildah` uses the shared component's `vfs` default — same as `forgejo-runners-restricted`. `vfs` copies the full image on every layer instead of copy-on-write, which is why graphroot is sized generously (100Gi, see below). We briefly tried patching `buildah` to `driver = "overlay"` (it holds `SYS_ADMIN`, and graphroot is a dedicated Longhorn volume so the old "can't nest overlayfs on overlayfs" constraint doesn't apply), and it worked for single, sequential builds — but under concurrent overlay mounts (e.g. a release workflow kicking off several image builds at once) it intermittently failed with `fuse: device /dev/fuse not found`, since native overlay-in-userns isn't reliably usable here and we never provisioned `/dev/fuse` for the fuse-overlayfs fallback. Reverted to `vfs` until that's understood better.

## Ephemeral Scratch on `longhorn-ephemeral-ssd`

The `scratchStorageClassName` value of the `forgejo-runner-site` ConfigMap, which `kustomization.yml` generates, names the class.  Both workers' build scratch (`docker`'s loop-mounted `/var/lib/docker` image, `buildah`'s graphroot) used to be `emptyDir`, so CI writes landed on the system NVMe of the node.  They are now generic ephemeral volumes on `longhorn-ephemeral-ssd` (`numberOfReplicas: 1`, `reclaimPolicy: Delete`).  Scratch data can be lost, so it needs no replica and no retention, and the cheaper SSD-tagged disks keep CI I/O off the NVMe tier.

## CPU Requests and `maxCapacity`

`buildah`'s `workflow` container requests `cpu: "1"` and has no CPU limit, so a build still uses each free core.  An earlier request of `cpu: "4"` kept jobs Pending on a busy cluster, because the `continuous-integration` priority class does not preempt other pods.  The runner then failed the job after its wait.  `maxCapacity: 2` caps how many jobs try to schedule at once.  When each job requested 4 cores, a value of `4` demanded up to 16 cores, which was more than the cluster had free.

## DNS and NetworkPolicy: Split by Trust Level

Job pods (`workflow-job`) get a dedicated resolver (`dnsPolicy: None` + `dnsConfig` pointing at `forgejo-runner-dns`, whose address is the `dnsServer` value of the `forgejo-runner-site` ConfigMap) so `code.tswn.us` and `ephemeral-container-registry.hogs.tswn.us` resolve to a Traefik `ClusterIP` (`172.17.255.250`, pinned in the `172.17.255.0/24` static-IP block) bound only to the `websecure-ci` entrypoint. That entrypoint only has Forgejo and ttl.sh registered as routers.  A compromised job pod that sends any Host header cannot reach another internal service behind Traefik. `connection-manager` is **not** attacker-controlled, so it deliberately keeps the original broad Traefik access (general `websecure` entrypoint, default cluster DNS).  A policy as narrow as the `workflow-job` policy broke task reporting, because its DNS does not go through the CI-only resolver.
