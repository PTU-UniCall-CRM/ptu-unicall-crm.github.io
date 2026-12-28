#!/usr/bin/env bash
# Disposable Postgres: stubs, setup + migration applied twice, assertions, rollback + reapply.
# Uses PGBIN (a folder with initdb, pg_ctl; PSQL overrides psql) when set, otherwise Docker.
set -euo pipefail
cd "$(dirname "$0")/../.."
if [ -n "${PGBIN:-}" ]; then
  data=$(mktemp -d); port=${PGPORT_TEST:-54329}
  "$PGBIN/initdb" -D "$data" -U postgres -A trust -E UTF8 >/dev/null
  "$PGBIN/pg_ctl" -D "$data" -o "-p $port -h 127.0.0.1" -l "$data.log" -w start >/dev/null
  trap '"$PGBIN/pg_ctl" -D "$data" -m immediate stop >/dev/null; rm -rf "$data" "$data.log"' EXIT
  psql_run() { "${PSQL:-$PGBIN/psql}" -q -v ON_ERROR_STOP=1 -h 127.0.0.1 -p $port -U postgres -o /dev/null -f "$1"; }
else
  name=unicall-db-test
  docker rm -f $name >/dev/null 2>&1 || true
  docker run -d --name $name -e POSTGRES_PASSWORD=test postgres:16-alpine >/dev/null
  trap 'docker rm -f $name >/dev/null' EXIT
  until docker exec $name pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; do sleep 1; done
  psql_run() { docker exec -i $name psql -q -v ON_ERROR_STOP=1 -h 127.0.0.1 -U postgres -o /dev/null < "$1"; }
fi
run() {
  local out
  if ! out=$(psql_run "$1" 2>&1); then echo "$out" | grep -v NOTICE; echo "FAILED: $1"; exit 1; fi
  echo "$out" | grep -E "WARNING|PASSED|skipped:" || true
}
run tests/db/stubs.sql
for pass in 1 2; do
  echo "apply pass $pass"
  run supabase_setup.sql
  run supabase/migrations/001_cloud_pipeline.sql
  run supabase/migrations/002_ig_staff_inbox.sql
  run supabase/migrations/003_admin_config.sql
  run supabase/migrations/005_lead_rules.sql
  run supabase/migrations/006_ai_requests.sql
  run supabase/migrations/007_school_visits.sql
  run supabase/migrations/009_staff_recordings.sql
  run supabase/migrations/010_source_change.sql
  run supabase/migrations/011_sync_status.sql
done
run tests/db/assert.sql
run tests/db/rules_assert.sql
run tests/db/ai_assert.sql
run tests/db/visits_assert.sql
run tests/db/sync_assert.sql
run tests/db/recordings_assert.sql
run supabase/rollback/009_staff_recordings.sql
run supabase/migrations/009_staff_recordings.sql
run tests/db/source_assert.sql
run supabase/rollback/011_sync_status.sql
run supabase/migrations/011_sync_status.sql
run supabase/rollback/010_source_change.sql
run supabase/migrations/010_source_change.sql
run supabase/rollback/007_school_visits.sql
run supabase/migrations/007_school_visits.sql
run supabase/rollback/006_ai_requests.sql
run supabase/migrations/006_ai_requests.sql
run supabase/rollback/001_cloud_pipeline.sql
run supabase/migrations/001_cloud_pipeline.sql
run supabase/rollback/002_ig_staff_inbox.sql
run supabase/migrations/002_ig_staff_inbox.sql
run supabase/rollback/003_admin_config.sql
run supabase/migrations/003_admin_config.sql
if psql_run supabase/migrations/004_owner_lock.sql >/dev/null 2>&1; then echo "FAILED: 004 ran without the owner account"; exit 1; fi
run tests/db/owner_seed.sql
run supabase/migrations/004_owner_lock.sql
run supabase_setup.sql # re-running setup must not reopen the lock
run supabase/migrations/003_admin_config.sql
run supabase/migrations/004_owner_lock.sql
run tests/db/owner_assert.sql
run supabase/rollback/004_owner_lock.sql
run supabase/migrations/004_owner_lock.sql
run supabase/rollback/005_lead_rules.sql
run supabase/migrations/005_lead_rules.sql
echo "DATABASE TESTS OK"
