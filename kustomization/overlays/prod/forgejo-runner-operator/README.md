# forgejo-runner-operator Overlay

This overlay runs the `operator` component of the `forgejo-runner` components of `marinatedconcrete/config`.  The component README explains the CRDs, the RBAC, and the webhook.  This file gives only the choices of this site.  The runner workloads are in `forgejo-runners-baseline`, `forgejo-runners-privileged`, and `forgejo-runners-restricted`.

## NetworkPolicy

The namespace denies all traffic by default.  The manager can connect only to the API server and to CoreDNS.  Only the API server can connect to the manager, on the `webhook-server` port.  Thus a job pod in a runner namespace cannot connect to the operator, as the component README recommends.
