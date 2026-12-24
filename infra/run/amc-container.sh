#!/usr/bin/env bash
# Entry point of the production image (Dockerfile). Usage: amc-container.sh [all|api|worker]   (default: all)
#   all     API and durable worker together on one host, sharing the /data volume.
#   api     API only.     worker  worker only (both need the same database and the same /data).
# "all" stops when either process stops, and exits non-zero unless it was asked to stop, so the host restarts both.
set -euo pipefail
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
role="${1:-all}"
data_root="${AMC_DATA_ROOT:-/data}"

if [[ "$(id -u)" == 0 ]]; then
  # A new volume is owned by root. Hand over the directories this service writes, then drop privileges for good.
  install -d -o amc -g amc "$data_root" "$AMC_EXPORT_ROOT" "$AMC_ARTIFACT_ROOT"
  export HOME=/home/amc
  exec setpriv --reuid amc --regid amc --init-groups -- "${BASH_SOURCE[0]}" "$role"
fi
for directory in "$AMC_EXPORT_ROOT" "$AMC_ARTIFACT_ROOT"; do
  [[ -d "$directory" && -w "$directory" ]] || { echo "$directory is missing or not writable" >&2; exit 1; }
done

case "$role" in
  api) exec "$here/amc-api.sh" ;;
  worker) exec "$here/amc-worker.sh" ;;
  all) ;;
  *) echo "usage: amc-container.sh [all|api|worker]" >&2; exit 2 ;;
esac

stopping=0
"$here/amc-api.sh" & api=$!
"$here/amc-worker.sh" & worker=$!
stop_children() { kill -TERM "$api" "$worker" 2>/dev/null || true; }  # one of them may already be gone
trap 'stopping=1; stop_children' TERM INT

status=0
wait -n "$api" "$worker" || status=$?
if [[ "$stopping" == 0 ]]; then
  echo "a service process stopped on its own (status $status); stopping the other" >&2
  stop_children
fi
wait "$api" || true      # their own output already says why they stopped
wait "$worker" || true
if [[ "$stopping" == 1 ]]; then exit 0; fi
exit $(( status == 0 ? 1 : status ))
