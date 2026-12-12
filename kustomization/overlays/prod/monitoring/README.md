# monitoring Overlay

This overlay runs the monitoring stack of the cluster: Prometheus, Alertmanager, Grafana, Loki, Alloy, kube-state-metrics, and prometheus-adapter.  This file gives only the choices of this site that the manifests do not make clear.

## Forgejo Worker Capacity

kube-state-metrics exports `spec.maxCapacity` of each `Worker` (`forgejo.tswn.us/v1alpha1`) as `kube_customresource_forgejo_worker_max_capacity`.  The `worker` label is the name of the `Worker`, which is also its `runs-on` label.  The `namespace` label is the runner namespace.  `rbac.extraRules` lets kube-state-metrics list and watch `workers`.

The runner operator can export its own metrics, but they are off.  A change to `spec.metrics` takes effect only after you delete the `connection-manager` Pod, and the delete fails the CI jobs that the Pod runs.

## Grafana Dashboards

Git is the source of the dashboards in the `CI` folder of Grafana.  The `grafana-dashboards-ci` ConfigMap holds the JSON files in `configmap/grafana/`.  The `ci` dashboard provider of Grafana loads the dashboards from these files.

To change a dashboard, edit its JSON file.  After ArgoCD updates the ConfigMap, the kubelet updates the files in the Pod within one or two minutes.  Grafana reads the files every 30 seconds and loads the change without a restart.  The ConfigMap name has no hash suffix, because a new name would restart Grafana.  `updateIntervalSeconds` must be more than `10`.  At `10` or less, Grafana waits for a file event that a ConfigMap update does not send.

You can edit and save a dashboard in the UI, for example to try a panel (`allowUiUpdates: true`).  Grafana keeps the save only until the next change to the JSON file, and then replaces the dashboard with the file.  To keep a change, export the JSON from the UI and commit it to the file.  When you remove a JSON file, Grafana deletes its dashboard (`disableDeletion: false`).

Each panel uses the `datasource` variable, so the JSON has no datasource UID.

## Forgejo CI Queue Dashboard

The `Forgejo CI queue` dashboard shows the Forgejo Actions jobs for each `runs-on` label.  The data comes from the `cnpg_forgejo_actions_jobs` and `cnpg_forgejo_actions_oldest_job_age_seconds` metrics of `forgejo-pg-cluster`, which only the primary exports.  Each query takes the `max` for each `runs_on` label, so that a switch of the primary does not count the jobs two times.  The cap panels join `runs_on` to the `worker` label of `kube_customresource_forgejo_worker_max_capacity`.
