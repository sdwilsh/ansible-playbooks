#!/bin/sh
# `preStop` hook.  gufo cancels each request in flight at SIGTERM, so wait
# until no server of the pod has one.
set -u

SETTLE=5

[ -n "${POD_IP:-}" ] && [ -n "${MODELS:-}" ] || exit 0

in_flight() {
  total=0
  # shellcheck disable=SC2034
  while IFS='|' read -r alias base shards port ctx extra kind; do
    [ -n "$alias" ] || continue
    # A `decision` server has no `/metrics`.
    [ "$kind" != decision ] || continue
    # gufo refuses /metrics with 503 when its connections are full.  A failed
    # scrape counts as busy.  WAIT_IDLE_SECONDS still ends the wait.
    if m=$(curl -fs --max-time 2 "http://$POD_IP:$port/metrics"); then
      n=$(printf '%s\n' "$m" |
        awk '/^(llamacpp:requests_(processing|deferred)|gufo_(asr|embedding|rerank|tts)_requests_in_flight)[ {]/ { sum += $NF } END { print sum + 0 }')
    else
      n=1
    fi
    total=$((total + n))
  done <<EOF2
$MODELS
EOF2
  echo "$total"
}

sleep "$SETTLE"
end=$(($(date +%s) + ${WAIT_IDLE_SECONDS:-0}))
while [ "$(in_flight)" != 0 ] && [ "$(date +%s)" -lt "$end" ]; do
  sleep 1
done
