#!/bin/sh
# Ask each model in `MODELS` for one answer, and exit 1 when one fails.  An
# embedding server also gets an image.  A `tts` server speaks one word.  Skip
# a Rollout stopped on purpose (`spec.replicas` 0).  Env: MODELS, ROLLOUT and
# SERVICE (host of the Service).
set -u

ATTEMPTS=3
PAUSE=15
TIMEOUT=180
BODY=/tmp/body
# A 32x32 JPEG, as Frigate sends its images.
IMAGE=/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAA0JCgsKCA0LCgsODg0PEyAVExISEyccHhcgLikxMC4pLSwzOko+MzZGNywtQFdBRkxOUlNSMj5aYVpQYEpRUk//2wBDAQ4ODhMREyYVFSZPNS01T09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT0//wAARCAAgACADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDgIbbPar0Np7VbgtunFadvadOKVGHtQw2KsZ8NlntV6Gx9qvpCsZA25b0qzFBI/t9OKupHDwfLbmfZH0WExTZQtrbOOK0Vg8tBgfMelWLS26cVdjtt8p44HFcdHEOGHXLvLRH55hsTdlS2s+MkVcjhLHCDA9e9W1tyzbB0HX61cjt8fIg57n0rCdZQXLHRL72+y/r8D6TC4m5//9k=

log() { echo "$(date -u +%H:%M:%S) $*"; }

[ -n "${MODELS:-}" ] && [ -n "${ROLLOUT:-}" ] && [ -n "${SERVICE:-}" ] || {
  log "FAIL: MODELS, ROLLOUT and SERVICE need a value"
  exit 1
}

sa=/var/run/secrets/kubernetes.io/serviceaccount
code=$(curl -sS --max-time 20 -o "$BODY" -w '%{http_code}' \
  --cacert "$sa/ca.crt" -H "Authorization: Bearer $(cat "$sa/token")" \
  "https://kubernetes.default.svc/apis/argoproj.io/v1alpha1/namespaces/$(cat "$sa/namespace")/rollouts/$ROLLOUT/scale") || code=000
if [ "$code" != 200 ]; then
  log "FAIL: scale of $ROLLOUT answered HTTP $code"
  exit 1
fi
# The API server pretty-prints JSON, so drop the white space first.  It omits
# `replicas` from `spec` when the value is 0.
if tr -d ' \n\t' < "$BODY" | grep -Eq '"spec":\{(\}|"replicas":0[,}])'; then
  log "SKIP: $ROLLOUT has 0 replicas"
  exit 0
fi

# Print nothing on success.  Print the reason on failure.
check() {
  alias=$1 port=$2 kind=$3
  : > "$BODY"
  base="http://$SERVICE:$port"
  case "$kind" in
    asr)
      code=$(curl -sS --max-time "$TIMEOUT" -o "$BODY" -w '%{http_code}' "$base/health") || code=000
      [ "$code" = 200 ] || { echo "GET /health answered HTTP $code"; return 1; }
      ;;
    decision)
      code=$(curl -sS --max-time "$TIMEOUT" -o "$BODY" -w '%{http_code}' \
        -H 'Content-Type: application/json' \
        -d "{\"model\":\"$alias\",\"state\":\"The light is green.\",\"questions\":{\"go\":{\"type\":\"noul\",\"instructions\":\"Is the light green?\"}}}" \
        "$base/v1/systemone") || code=000
      [ "$code" = 200 ] || { echo "POST /v1/systemone answered HTTP $code: $(head -c 200 "$BODY")"; return 1; }
      grep -Eq '"noul"[[:space:]]*:[[:space:]]*(0(\.[0-9]+)?|1(\.0+)?)[,}[:space:]]' "$BODY" ||
        { echo "no probability in: $(head -c 200 "$BODY")"; return 1; }
      ;;
    tts)
      # CustomVoice needs a speaker.  The answer is a WAV file, and a header
      # alone is 44 bytes.
      out=$(curl -sS --max-time "$TIMEOUT" -o "$BODY" -w '%{http_code} %{size_download}' \
        -H 'Content-Type: application/json' \
        -d "{\"model\":\"$alias\",\"voice\":\"ryan\",\"input\":\"Hello.\",\"response_format\":\"wav\"}" \
        "$base/v1/audio/speech") || out="000 0"
      [ "${out% *}" = 200 ] || { echo "POST /v1/audio/speech answered HTTP ${out% *}: $(head -c 200 "$BODY")"; return 1; }
      [ "${out#* }" -gt 1000 ] || { echo "audio of ${out#* } bytes is too short"; return 1; }
      [ "$(head -c 4 "$BODY")" = RIFF ] || { echo "the answer is not a WAV file"; return 1; }
      ;;
    embedding)
      code=$(curl -sS --max-time "$TIMEOUT" -o "$BODY" -w '%{http_code}' \
        -H 'Content-Type: application/json' \
        -d "{\"model\":\"$alias\",\"input\":\"hello world\"}" "$base/v1/embeddings") || code=000
      [ "$code" = 200 ] || { echo "POST /v1/embeddings answered HTTP $code: $(head -c 200 "$BODY")"; return 1; }
      grep -Eq '"embedding"[[:space:]]*:[[:space:]]*\[[[:space:]]*-?[0-9]' "$BODY" ||
        { echo "no embedding in: $(head -c 200 "$BODY")"; return 1; }
      # Frigate's request: one text and one image, each with a vector back.
      # A server without `/props` gets the default media marker.  Some builds
      # serve images on the GPU only, and this check fails on those.
      code=$(curl -sS --max-time "$TIMEOUT" -o "$BODY" -w '%{http_code}' \
        -H 'Content-Type: application/json' \
        -d "{\"model\":\"$alias\",\"content\":[{\"prompt_string\":\"a test\"},{\"prompt_string\":\"<__media__>\\n\",\"multimodal_data\":[\"$IMAGE\"]}]}" \
        "$base/embeddings") || code=000
      [ "$code" = 200 ] || { echo "POST /embeddings with an image answered HTTP $code: $(head -c 200 "$BODY")"; return 1; }
      [ "$(tr -d ' \n\t' < "$BODY" | grep -Eo '"embedding":\[\[?-?[0-9]' | wc -l)" -ge 2 ] ||
        { echo "fewer than 2 vectors for an image and a text in: $(head -c 200 "$BODY")"; return 1; }
      ;;
    *)
      code=$(curl -sS --max-time "$TIMEOUT" -o "$BODY" -w '%{http_code}' \
        -H 'Content-Type: application/json' \
        -d "{\"model\":\"$alias\",\"messages\":[{\"role\":\"user\",\"content\":\"Reply with the single word: ready\"}],\"max_tokens\":1000,\"temperature\":0,\"reasoning_effort\":\"none\"}" \
        "$base/v1/chat/completions") || code=000
      [ "$code" = 200 ] || { echo "POST /v1/chat/completions answered HTTP $code: $(head -c 200 "$BODY")"; return 1; }
      grep -Eq '"content"[[:space:]]*:[[:space:]]*"[^"]' "$BODY" ||
        { echo "empty content in: $(head -c 200 "$BODY")"; return 1; }
      ;;
  esac
}

failed=0
# The record has the same fields for each script.
# shellcheck disable=SC2034
while IFS='|' read -r alias base shards port ctx extra kind; do
  [ -n "$alias" ] || continue
  attempt=1
  while :; do
    if reason=$(check "$alias" "$port" "${kind:-llm}"); then
      log "PASS: $alias port $port"
      break
    fi
    log "attempt $attempt of $ATTEMPTS failed for $alias: $reason"
    if [ "$attempt" -ge "$ATTEMPTS" ]; then
      log "FAIL: $alias port $port"
      failed=1
      break
    fi
    attempt=$((attempt + 1))
    sleep "$PAUSE"
  done
done <<EOT
$MODELS
EOT

exit "$failed"
