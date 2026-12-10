#!/usr/bin/env bash
set -euo pipefail

# Read the vault password from Proton Pass into a tmpfs directory that the
# devcontainer mounts.  The devcontainer runs this script on the host before it
# starts.  If it fails, run it again; a running container sees the new file.
cd "$(dirname "$0")/.."

uri=${ANSIBLE_VAULT_PASS_URI:-"pass://Secrets/ansible-vault/password"}
# devcontainer.json uses the same fallback for its mount.
dir="${XDG_RUNTIME_DIR:-/tmp}/ansible-playbooks-vault"

umask 077
# The devcontainer mount needs the directory, also when Proton Pass fails.
mkdir -p -- "${dir}"
if [[ -z ${XDG_RUNTIME_DIR:-} ]]; then
    echo "XDG_RUNTIME_DIR is not set, so there is no tmpfs for the password" >&2
    exit 1
fi
pending=$(mktemp "${dir}/.password.XXXXXXXX")
trap 'rm -f -- "${pending}"' EXIT
pass-cli item view "${uri}" > "${pending}"
mv -fT -- "${pending}" "${dir}/password"
echo "Unlocked the vault."
