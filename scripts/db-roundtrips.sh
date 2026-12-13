#!/usr/bin/env bash
# The database round trips of a panel opening and one message, per request, with the code that makes them.
# Needs a Postgres (EVOKAI_TEST_DATABASE_URL=postgresql://...): the suite's round-trip budget test, printed.
#
#   EVOKAI_TEST_DATABASE_URL=postgresql://... scripts/db-roundtrips.sh
#
# A warm turn is also printed per phase (started, first text, done, after done). With
# EVOKAI_ROUNDTRIPS_LATENCY_MS=23 each round trip waits that long, as a database in another region does, so the
# times show what runs in sequence; EVOKAI_ROUNDTRIPS_ROUNDS sets how many warm turns run first and
# EVOKAI_ROUNDTRIPS_REPORT=calls lists each statement in its phase.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ -z "${EVOKAI_TEST_DATABASE_URL:-}" ]]; then
  echo "db-roundtrips needs EVOKAI_TEST_DATABASE_URL (postgresql://...)" >&2
  exit 1
fi
EVOKAI_ROUNDTRIPS_REPORT=1 uv run --no-sync pytest -q -s -p no:randomly tests/test_db_roundtrips.py
