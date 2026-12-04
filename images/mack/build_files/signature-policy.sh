#!/bin/bash

set -ouex pipefail

rsync -rvK /ctx/signing/ /

# bootc --enforce-container-sigpolicy reads only the default entry, and
# refuses insecureAcceptAnything there.
policy=/etc/containers/policy.json
jq --slurpfile mack /ctx/signature-policy.json \
    '.default = [{"type": "reject"}]
    | .transports.docker[""] = [{"type": "insecureAcceptAnything"}]
    | .transports.docker["ghcr.io/sdwilsh/mack"] = $mack[0]' \
    "$policy" > /tmp/policy.json
cat /tmp/policy.json > "$policy"
rm /tmp/policy.json
