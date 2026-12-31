#!/usr/bin/env bash
set -euo pipefail

# Upgrade the Longhorn engine of the volumes of one CNPG cluster to the default
# engine image.  Longhorn cannot live-upgrade a strict-local volume, so each
# instance stops while its volumes upgrade offline.  The standbys go first.
# Then a standby becomes the primary, and the old primary upgrades.

if [[ $# -ne 2 ]]; then
    echo "usage: $0 <namespace> <cluster>" >&2
    exit 2
fi
ns=$1
cluster=$2
lh=longhorn-system
paused=false

log() {
    echo "$(date -u +%H:%M:%SZ) ${cluster}: $*"
}

# Run the check in $2 and the next arguments until it passes or $1 seconds go by.
wait_for() {
    local deadline=$((SECONDS + $1))
    shift
    until "$@"; do
        if ((SECONDS >= deadline)); then
            log "timed out: $*"
            return 1
        fi
        sleep 5
    done
}

cluster_json() {
    kubectl -n "${ns}" get "clusters.postgresql.cnpg.io/${cluster}" -o json
}

primary() {
    cluster_json | jq -r .status.currentPrimary
}

is_primary() {
    [[ $(primary) == "$1" ]]
}

cluster_healthy() {
    cluster_json | jq -e '.status.phase == "Cluster in healthy state"
        and .status.readyInstances == .spec.instances' >/dev/null
}

# All standbys stream from the primary, so the cluster has no lag to recover.
standbys_streaming() {
    local p expected count
    p=$(primary)
    expected=$(($(cluster_json | jq .spec.instances) - 1))
    count=$(kubectl -n "${ns}" exec "${p}" -c postgres -- \
        psql -tAc "select count(*) from pg_stat_replication where state = 'streaming'")
    [[ ${count} -eq ${expected} ]]
}

cluster_ready() {
    cluster_healthy && standbys_streaming
}

volumes() {
    kubectl -n "${ns}" get pvc -l "cnpg.io/cluster=${cluster},cnpg.io/instanceName=$1" \
        -o jsonpath='{.items[*].spec.volumeName}'
}

volume_field() {
    kubectl -n "${lh}" get "volumes.longhorn.io/$1" -o jsonpath="{$2}"
}

needs_upgrade() {
    local v
    for v in $(volumes "$1"); do
        [[ $(volume_field "${v}" .status.currentImage) != "${target}" ]] && return 0
    done
    return 1
}

volumes_in_state() {
    local state=$1 v
    shift
    for v in "$@"; do
        [[ $(volume_field "${v}" .status.state) == "${state}" ]] || return 1
    done
}

volumes_upgraded() {
    local v
    for v in "$@"; do
        [[ $(volume_field "${v}" .status.currentImage) == "${target}" ]] || return 1
    done
}

pause() {
    kubectl -n "${ns}" annotate --overwrite "clusters.postgresql.cnpg.io/${cluster}" \
        cnpg.io/reconciliationLoop=disabled >/dev/null
    paused=true
    log "reconciliation paused"
}

# The operator does no failover while the reconciliation is paused, so every
# exit resumes it.
resume() {
    if [[ ${paused} == true ]]; then
        kubectl -n "${ns}" annotate "clusters.postgresql.cnpg.io/${cluster}" \
            cnpg.io/reconciliationLoop- >/dev/null
        paused=false
        log "reconciliation resumed"
    fi
}
trap resume EXIT

upgrade_instance() {
    local instance=$1 vols v
    read -r -a vols <<<"$(volumes "${instance}")"
    log "${instance}: upgrading ${vols[*]}"

    pause
    kubectl -n "${ns}" delete pod "${instance}" --timeout=10m >/dev/null
    log "${instance}: pod deleted"
    wait_for 600 volumes_in_state detached "${vols[@]}"
    log "${instance}: volumes detached"
    for v in "${vols[@]}"; do
        kubectl -n "${lh}" patch "volumes.longhorn.io/${v}" --type merge \
            -p "{\"spec\":{\"image\":\"${target}\"}}" >/dev/null
    done
    wait_for 300 volumes_upgraded "${vols[@]}"
    log "${instance}: volumes upgraded"
    resume

    wait_for 1800 cluster_ready
    log "${instance}: back in the cluster"
}

target=$(kubectl -n "${lh}" get settings.longhorn.io default-engine-image -o jsonpath='{.value}')
log "target engine image ${target}"
wait_for 60 cluster_ready

for instance in $(cluster_json | jq -r '.status.instanceNames[]'); do
    if [[ ${instance} != "$(primary)" ]] && needs_upgrade "${instance}"; then
        upgrade_instance "${instance}"
    fi
done

old=$(primary)
if needs_upgrade "${old}"; then
    new=$(cluster_json | jq -r --arg old "${old}" \
        'first(.status.instanceNames[] | select(. != $old))')
    log "switchover from ${old} to ${new}"
    kubectl cnpg promote -n "${ns}" "${cluster}" "${new}"
    wait_for 600 is_primary "${new}"
    wait_for 1800 cluster_ready
    log "switchover done"
    upgrade_instance "${old}"
fi

log "all volumes on ${target}"
