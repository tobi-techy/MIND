#!/bin/sh
# One machine owns the SQLite volume, so the API and the worker run side by side
# here rather than as two Fly process groups (a volume attaches to one machine).
set -eu

DB="${PRIOR_DB:-/data/prior.db}"
PORT="${PORT:-8080}"

worker_flags="--interval ${PRIOR_WORKER_INTERVAL:-60} --distill-interval ${PRIOR_DISTILL_INTERVAL:-900}"
if [ "${PRIOR_WORKER_LIVE:-1}" = "1" ]; then
  worker_flags="$worker_flags --live"
fi

if [ "${PRIOR_WORKER:-1}" = "1" ]; then
  (
    # Restart the worker if it exits; the API keeps serving either way.
    while true; do
      # shellcheck disable=SC2086
      prior worker --db "$DB" $worker_flags || echo "worker exited with $?, restarting in 10s" >&2
      sleep 10
    done
  ) &
fi

exec prior serve --db "$DB" --host 0.0.0.0 --port "$PORT"
