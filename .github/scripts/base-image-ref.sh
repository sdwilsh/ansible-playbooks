#!/usr/bin/env bash
set -euo pipefail

# Print the one marinatedconcrete/config image reference, with its digest, that
# a Containerfile pins.
# Usage: base-image-ref.sh <containerfile> <image>

containerfile=$1
name=$2

image=$(grep -oE "ghcr\.io/marinatedconcrete/${name}:[^ @]+@sha256:[a-f0-9]{64}" "${containerfile}" || true)
if [[ $(wc -l <<< "${image}") -ne 1 || -z "${image}" ]]; then
    echo "${containerfile} must pin exactly one ${name} digest." >&2
    exit 1
fi
echo "${image}"
