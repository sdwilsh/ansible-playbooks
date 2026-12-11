#!/usr/bin/env bash
set -euo pipefail

# Verify the keyless signature of the kairos-fedora digest that the
# Containerfile pins.  The marinatedconcrete/config release workflow on main
# signs each release.

containerfile="$(dirname "$0")/Containerfile"
image=$(grep -oE 'ghcr\.io/marinatedconcrete/kairos-fedora:[^ @]+@sha256:[a-f0-9]{64}' "${containerfile}" || true)
if [[ $(wc -l <<< "${image}") -ne 1 || -z "${image}" ]]; then
    echo "${containerfile} must pin exactly one kairos-fedora digest." >&2
    exit 1
fi

cosign verify "${image}" \
    --certificate-identity https://github.com/marinatedconcrete/config/.github/workflows/release-package.yml@refs/heads/main \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com > /dev/null
echo "Verified ${image}"
