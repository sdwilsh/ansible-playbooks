#!/usr/bin/env bash
set -euo pipefail

# Verify the keyless signature of the marinatedconcrete/config image digest
# that a Containerfile pins.  The named workflow on main signs each release.
# Usage: verify-base-image.sh <containerfile> <image> <workflow file>

containerfile=$1
name=$2
workflow=$3

image=$(grep -oE "ghcr\.io/marinatedconcrete/${name}:[^ @]+@sha256:[a-f0-9]{64}" "${containerfile}" || true)
if [[ $(wc -l <<< "${image}") -ne 1 || -z "${image}" ]]; then
    echo "${containerfile} must pin exactly one ${name} digest." >&2
    exit 1
fi

cosign verify "${image}" \
    --certificate-identity "https://github.com/marinatedconcrete/config/.github/workflows/${workflow}@refs/heads/main" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com > /dev/null
echo "Verified ${image}"
