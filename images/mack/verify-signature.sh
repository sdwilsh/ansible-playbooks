#!/usr/bin/env bash
set -euo pipefail

# Copy image $1 to $2 with the signature check that mack hosts run.  Both
# arguments use skopeo transport syntax, for example docker://IMAGE.

source_image="$1"
dest_image="$2"
files="$(cd "$(dirname "$0")/build_files" && pwd)"
policy="$(mktemp)"
scratch="$(mktemp -d)"
trap 'rm -rf "${policy}" "${scratch}"' EXIT

copy_with_keys() {
    local keys="$1" dest="$2"
    jq --argjson keys "${keys}" \
        '{default: [{type: "reject"}], transports: {docker: {"ghcr.io/sdwilsh/mack": map(.keyPaths = $keys)}}}' \
        "${files}/signature-policy.json" > "${policy}"
    skopeo copy \
        --policy "${policy}" \
        --registries.d "${files}/signing/etc/containers/registries.d" \
        "${source_image}" "${dest}"
}

# The host policy accepts the image if one key verifies, so first check that
# each key signed it.
for key in "${files}"/signing/etc/pki/containers/*.pub; do
    echo "Checking the signature of $(basename "${key}")..."
    copy_with_keys "$(jq -n --arg key "${key}" '[$key]')" "dir:${scratch}/$(basename "${key}")"
    rm -rf "${scratch:?}/$(basename "${key}")"
done

copy_with_keys "$(printf '%s\n' "${files}"/signing/etc/pki/containers/*.pub | jq -R . | jq -s .)" "${dest_image}"
