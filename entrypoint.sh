#!/bin/sh
set -e

# Materialise the service-account keys from environment variables.
#
# Both scripts call Credentials.from_service_account_file(<path>), so they need real files
# on disk — but the keys must not live in the image or the repo. Railway injects them as
# JSON strings and this writes them out at boot, so the key exists only in the running
# container's filesystem.
#
# master_controller.py and console_worker.py use two DIFFERENT service accounts
# (cred.json vs ss.json). If one account covers both, set MASTER_CREDS_JSON only and
# leave WORKER_CREDS_JSON unset — the fallback below points the worker at the same file.

mkdir -p /app/secrets

if [ -n "$MASTER_CREDS_JSON" ]; then
  printf '%s' "$MASTER_CREDS_JSON" > /app/secrets/master.json
  chmod 600 /app/secrets/master.json
  export MASTER_CREDS_FILE="${MASTER_CREDS_FILE:-/app/secrets/master.json}"
fi

if [ -n "$WORKER_CREDS_JSON" ]; then
  printf '%s' "$WORKER_CREDS_JSON" > /app/secrets/worker.json
  chmod 600 /app/secrets/worker.json
  export WORKER_CREDS_FILE="${WORKER_CREDS_FILE:-/app/secrets/worker.json}"
elif [ -n "$MASTER_CREDS_JSON" ]; then
  # One account for both roles.
  export WORKER_CREDS_FILE="${WORKER_CREDS_FILE:-/app/secrets/master.json}"
fi

# Fail loudly and immediately rather than 30 seconds later inside a Google auth traceback.
if [ -z "$MASTER_CREDS_FILE" ] || [ ! -f "$MASTER_CREDS_FILE" ]; then
  echo "FATAL: no master service-account key. Set MASTER_CREDS_JSON to the full contents of the JSON key file." >&2
  exit 1
fi

mkdir -p "${JSON_LOG_PATH:-/app/LLM_Json}"

echo "boot: master creds=$MASTER_CREDS_FILE  worker creds=${WORKER_CREDS_FILE:-<unset>}  logs=${JSON_LOG_PATH:-/app/LLM_Json}"

exec "$@"
