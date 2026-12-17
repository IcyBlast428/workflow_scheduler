#!/usr/bin/env bash
# Run only synthetic workloads. Never load service configuration or reuse its DB.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
# Parse the entire run before blocking on a workload. A checkout during a long
# drill must not cause Bash to read the tail of a newer script on return.
run_isolated_drill() {
  case "${1:-}" in
    peak) command=(scripts/benchmark_dispatch_capacity.py --scenario peak --catalog 100 --plans 100
                   --duration 4 --concurrency 4 --interval-ms 1000 --expiry 600 --strict) ;;
    outage|faults|soak) command=(scripts/stability_drill.py "$1") ;;
    regression) command=(scripts/test_backend.py test_dispatch_replay_audit test_dispatch_replay_metrics
                         test_dispatch_replay_soak test_stability_drill test_scheduler_stability
                         test_scheduler_resilience test_queue_protection test_dispatch_queue
                         test_execution_handoff test_dispatch_runtime_recovery test_maintenance_resilience
                         test_operations test_failure_log_tail test_platform_pool_recovery) ;;
    *) echo "Usage: $0 peak|outage|faults|soak|regression [options]" >&2; exit 2 ;;
  esac
  shift
  export POSTGRES_PASSWORD
  POSTGRES_PASSWORD=$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(24))')
  tag="drill_$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(12))')"
  container=$(docker run --pull never --rm -d --name "wfs-$tag" --cpus 0.35 --memory 384m \
    --pids-limit 96 --tmpfs /var/lib/postgresql:rw,size=224m --publish 127.0.0.1::5432 \
    -e POSTGRES_USER=wfstest -e POSTGRES_DB=wfstest -e POSTGRES_PASSWORD \
    postgres:18.1 -c cluster_name="$tag" -c shared_buffers=24MB -c max_connections=40 \
    -c min_wal_size=32MB -c max_wal_size=64MB)
  trap 'docker stop -t 5 "$container" >/dev/null' EXIT
  port=$(docker port "$container" 5432/tcp)
  [[ "$port" =~ ^127\.0\.0\.1:[0-9]+$ ]]
  for i in {1..60}; do
    if docker exec "$container" pg_isready -q -h 127.0.0.1 -U wfstest; then break; fi
    if ((i == 60)); then echo "Disposable PostgreSQL did not become ready" >&2; exit 1; fi
    sleep 0.5
  done
  env -i PATH="$PATH" HOME="$HOME" LANG=C.UTF-8 TZ=Asia/Shanghai PYTHONUNBUFFERED=1 \
    WFS_CI_POSTGRES=true PGHOST=127.0.0.1 PGPORT="${port##*:}" PGDATABASE=wfstest \
    PGPASSWORD="$POSTGRES_PASSWORD" DRILL_CLUSTER="$tag" \
    nice -n 15 .venv/bin/python "${command[@]}" "$@"
}
run_isolated_drill "$@"; exit "$?"
