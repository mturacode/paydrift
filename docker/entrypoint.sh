#!/bin/sh
# Run PayDrift once, or every PAYDRIFT_INTERVAL_SECONDS seconds.
#
# Exit codes from `paydrift audit`: 0 clean, 1 drift found, 2 error,
# 3 alerts could not be delivered. In scheduled mode every result is logged
# and the loop goes on; a stop signal ends it.
set -eu

interval="${PAYDRIFT_INTERVAL_SECONDS:-0}"

case "$interval" in
  ''|*[!0-9]*)
    echo "paydrift-entrypoint: PAYDRIFT_INTERVAL_SECONDS must be a whole number of seconds." >&2
    exit 2
    ;;
esac

if [ "$interval" -eq 0 ]; then
  exec paydrift "$@"
fi

if [ "$interval" -lt 60 ]; then
  echo "paydrift-entrypoint: PAYDRIFT_INTERVAL_SECONDS must be 0 (run once) or at least 60." >&2
  exit 2
fi

sleeper=""
stop() {
  if [ -n "$sleeper" ]; then
    kill "$sleeper" 2>/dev/null || true
  fi
  echo "paydrift-entrypoint: stopping."
  exit 0
}
trap stop TERM INT

while :; do
  started="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  set +e
  paydrift "$@"
  status=$?
  set -e
  case "$status" in
    0) result="clean" ;;
    1) result="drift found" ;;
    3) result="drift found, alert delivery failed" ;;
    *) result="error" ;;
  esac
  echo "paydrift-entrypoint: run started $started finished with exit $status ($result); next in ${interval}s."
  sleep "$interval" &
  sleeper=$!
  wait "$sleeper" || true
  sleeper=""
done
