#!/bin/bash

set -ouex pipefail

# renovate: datasource=github-releases depName=openpubkey/opkssh
OPKSSH_VERSION=0.21.0

rsync -rvK /ctx/opkssh/ /
chown 473:473 /etc/alloy/opkssh.alloy
systemd-sysusers /usr/lib/sysusers.d/opkssh.conf
OPKSSH_EXPECTED_ID="$(awk '$1 == "u" && $2 == "opksshuser" { print $3 }' /usr/lib/sysusers.d/opkssh.conf)"
OPKSSH_ACTUAL_ID="$(getent group opksshuser | cut -d: -f3)"
if [[ "${OPKSSH_ACTUAL_ID}" != "${OPKSSH_EXPECTED_ID}" ]]; then
    echo "opksshuser has GID ${OPKSSH_ACTUAL_ID}, not ${OPKSSH_EXPECTED_ID}.  sysusers selects another ID when the fixed ID is in use." >&2
    exit 1
fi
systemctl enable opkssh-configure-selinux.service opkssh-pin-group.service
chown -R root:opksshuser /etc/opk
chmod -R o= /etc/opk

# Grab the te file for selinux so it can be installed/updated at boot.
curl --fail \
    -o \
    /usr/share/opkssh/opkssh.te https://raw.githubusercontent.com/openpubkey/opkssh/refs/tags/v${OPKSSH_VERSION}/opkssh.te
# OpenSSH 10 runs AuthorizedKeysCommand in sshd_session_t, but opkssh.te grants
# sshd_t.  Retarget it, as the upstream installer does, until opkssh.te names
# sshd_session_t itself.
if ! grep -q '\bsshd_session_t\b' /usr/share/opkssh/opkssh.te; then
    sed -i 's/\bsshd_t\b/sshd_session_t/g' /usr/share/opkssh/opkssh.te
fi

# Determine what architecture we are building for because some packages do not
# label with the output from arch.
echo "Picking the correct target architecture from platform '${TARGETPLATFORM}'..."
TARGETARCHITECTURE=""
case "${TARGETPLATFORM}" in
    linux/amd64)
        TARGETARCHITECTURE="amd64"
        ;;
    linux/arm64)
        TARGETARCHITECTURE="arm64"
        ;;
    *)
        echo "Unable to determine target architecture!"
        exit 1
        ;;
esac

dnf install --setopt=install_weak_deps=False -y \
    checkpolicy \
    https://github.com/openpubkey/opkssh/releases/download/v${OPKSSH_VERSION}/opkssh_${OPKSSH_VERSION}_linux_${TARGETARCHITECTURE}.rpm
