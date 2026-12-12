# monitoring Overlay

This overlay runs the monitoring stack of the cluster: Prometheus, Alertmanager, Grafana, Loki, Alloy, kube-state-metrics, and prometheus-adapter.  This file gives only the choices of this site that the manifests do not make clear.

## Forgejo Worker Capacity

kube-state-metrics exports `spec.maxCapacity` of each `Worker` (`forgejo.tswn.us/v1alpha1`) as `kube_customresource_forgejo_worker_max_capacity`.  The `worker` label is the name of the `Worker`, which is also its `runs-on` label.  The `namespace` label is the runner namespace.  `rbac.extraRules` lets kube-state-metrics list and watch `workers`.

The runner operator can export its own metrics, but they are off.  A change to `spec.metrics` takes effect only after you delete the `connection-manager` Pod, and the delete fails the CI jobs that the Pod runs.
