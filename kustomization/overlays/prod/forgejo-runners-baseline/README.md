# forgejo-runners-baseline Overlay

This overlay runs the `container` worker of the `forgejo-runner` components of `marinatedconcrete/config`, under the `baseline` [Pod Security Standard](https://kubernetes.io/docs/concepts/security/pod-security-standards/).  It is for jobs that must run as root, such as the Hermes profile evals.  Those evals run as root so that they can start Hermes as a different user.  Hermes then cannot read the model key, the eval cases, or the logs.  The `forgejo-runners-restricted` workers forbid root, so those jobs fail there.

Jobs select this worker with the `container-root` label and request root with `container.options: --user 0`.  Other jobs must use `forgejo-runners-restricted`.

The runner is registered only for `marinatedconcrete/hermes-eval-harness`.  A profile repository that runs the evals needs its own registration, or a registration for the organization.

## Root Only in a User Namespace

The `container` component sets `hostUsers: false`, so root in the job container is not root on the node.  [The patch](patches/allow_root_in_user_namespace.yml) fails the build if the component stops setting it.  The `baseline` standard does not require `hostUsers: false`, so this patch is the only guard.

The patch lets jobs use UID and GID `0`, and adds these capabilities to the job container:

- `SETUID` and `SETGID`, to start a process as another user.
- `CHOWN`, `DAC_OVERRIDE`, and `FOWNER`, to reset files that the other user owns.

The eval harness tests fail if any one of the five is removed.  The `restricted` standard forbids these capabilities.  `allowPrivilegeEscalation` stays `false`, so a setuid binary does not give a process more capabilities.

## Site Values

`kustomization.yml` generates the `forgejo-runner-site` ConfigMap, which gives the worker the address of the CI resolver.  The `forgejo-runner-registries-mirror` component merges the Docker Hub mirror into `registries.conf`.  This namespace uses the same CI-only resolver, Traefik entrypoint, and NetworkPolicies as `forgejo-runners-restricted`.  See the README of `forgejo-runners-privileged` for the reasons.

## Worker Capacity

The worker has the `maxCapacity` of the component, `2`.  It has no resource profiles, because their size labels would be the same as the labels of `forgejo-runners-restricted`.  Each job requests 1 CPU and 1536 MiB, with limits of 2 CPUs and 3 GiB.  A local run of the eval harness tests used up to 2 CPUs and 1.1 GiB.

## Remove When Job Services Run

This worker is temporary.  When the runner operator runs [job services](https://code.tswn.us/marinatedconcrete/forgejo-runner-operator/issues/402), Hermes can run in a service container, and the job can run without root.  Then remove this overlay.
