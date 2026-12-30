#!/usr/bin/env bash

set -euo pipefail

OPKSSH_ID="$(awk '$1 == "u" && $2 == "opksshuser" { print $3 }' /usr/lib/sysusers.d/opkssh.conf)"

# systemd-sysusers does not change the IDs of an account that exists.
# groupmod and usermod fail when an account in /usr/lib/passwd uses the old
# ID, so edit the /etc entries directly.
if ! grep -q "^opksshuser:[^:]*:${OPKSSH_ID}:${OPKSSH_ID}:" /etc/passwd; then
    sed -i -E "s/^opksshuser:([^:]*):[0-9]+:[0-9]+:/opksshuser:\1:${OPKSSH_ID}:${OPKSSH_ID}:/" /etc/passwd
fi
if ! grep -q "^opksshuser:[^:]*:${OPKSSH_ID}:" /etc/group; then
    sed -i -E "s/^opksshuser:([^:]*):[0-9]+:/opksshuser:\1:${OPKSSH_ID}:/" /etc/group
fi

# opkssh refuses each login if a file in /etc/opk does not have the group
# opksshuser.  bootc keeps an /etc file that is not the same as the image
# file.  That file keeps the old GID.
find /etc/opk ! -group opksshuser -exec chgrp --no-dereference opksshuser {} +
