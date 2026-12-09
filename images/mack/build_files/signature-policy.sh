#!/bin/bash

set -ouex pipefail

rsync -rvK /ctx/signing/ /

# bootc --enforce-container-sigpolicy reads only the default entry, and
# refuses insecureAcceptAnything there.  The image trusts each public key in
# signing/etc/pki/containers, so a host accepts the old and the new key
# during a key rotation.  podman build copies a cached image from
# containers-storage, so that transport must accept images.
keys="$(find /ctx/signing/etc/pki/containers -name '*.pub' -printf '/etc/pki/containers/%f\n' | jq -R . | jq -s 'sort')"
policy=/etc/containers/policy.json
jq --slurpfile mack /ctx/signature-policy.json --argjson keys "${keys}" \
    '.default = [{"type": "reject"}]
    | .transports["containers-storage"][""] = [{"type": "insecureAcceptAnything"}]
    | .transports.docker[""] = [{"type": "insecureAcceptAnything"}]
    | .transports.docker["ghcr.io/sdwilsh/mack"] = ($mack[0] | map(.keyPaths = $keys))' \
    "$policy" > /tmp/policy.json
cat /tmp/policy.json > "$policy"
rm /tmp/policy.json
