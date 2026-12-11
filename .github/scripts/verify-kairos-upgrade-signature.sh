#!/usr/bin/env bash
# Fail unless one of the mack public keys signed each NodeOpUpgrade image that
# differs from the base ref.  An unchanged image is already in use.
set -euo pipefail

base_ref="${1:-origin/main}"
dir=kustomization/overlays/prod/kairos-operator/nodeopupgrade
keys=images/mack/build_files/signing/etc/pki/containers

image() {
  grep -m1 -oE 'image: +\S+' | sed -E 's/image: +//'
}

status=0
for file in "${dir}"/*.yml; do
  new=$(image <"${file}")
  old=$(git show "${base_ref}:${file}" 2>/dev/null | image || true)
  if [[ "${new}" == "${old}" ]]; then
    echo "${file}: ${new} is unchanged."
    continue
  fi
  if [[ ! "${new}" =~ @sha256:[a-f0-9]{64}$ ]]; then
    echo "${file}: ${new} has no digest." >&2
    status=1
    continue
  fi
  signer=
  for key in "${keys}"/*.pub; do
    if error=$(cosign verify --key "${key}" "${new}" 2>&1 >/dev/null); then
      signer=$(basename "${key}")
      break
    fi
  done
  if [[ -z "${signer}" ]]; then
    echo "${file}: no key in ${keys} signed ${new}.  Last cosign error: ${error##*$'\n'}" >&2
    status=1
  else
    echo "${file}: ${signer} signed ${new}."
  fi
done
exit "${status}"
