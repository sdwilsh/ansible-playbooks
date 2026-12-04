#!/usr/bin/env bash

set -euo pipefail

OPKSSH_ID="$(awk '$1 == "u" && $2 == "opksshuser" { print $3 }' /usr/lib/sysusers.d/opkssh.conf)"

# systemd-sysusers does not change the GID of a group that exists.  opkssh
# refuses each login if a file in /etc/opk does not have the group opksshuser.
current_id="$(getent group opksshuser | cut -d: -f3)"
if [[ "${current_id}" != "${OPKSSH_ID}" ]]; then
    groupmod --gid "${OPKSSH_ID}" opksshuser
fi

# bootc keeps an /etc file that is not the same as the image file.  That
# file keeps the old GID after groupmod.
find /etc/opk ! -group opksshuser -exec chgrp --no-dereference opksshuser {} +
