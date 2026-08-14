import sys
print("Python executable:", sys.executable, flush=True)
print("Python version:", sys.version, flush=True)

import os
import json
import time
import signal
import subprocess
import gspread
from google.oauth2.service_account import Credentials

# =========================================================
# CONFIG FOR MASTER SHEET
# =========================================================
# Every value falls back to your original local path, so nothing changes on your Mac.
# On Railway, set these as environment variables in the service's Variables tab.
MASTER_SPREADSHEET_ID = os.environ.get("MASTER_SPREADSHEET_ID", "1BXg6CVPdBRfVuTXU0psoBwLUYKsOkOvZOtQX9gZ8DIA")
MASTER_TAB_NAME        = os.environ.get("MASTER_TAB_NAME", "LLM Consoles")
credFile               = os.environ.get("MASTER_CREDS_FILE", "/home/tracxn-lp-460/Desktop/promptCachingPython/cred.json")

# Railway has no local disk to point at for cred.json, and the filesystem is ephemeral
# (wiped on every redeploy/restart) so a mounted file isn't durable either. The standard
# Railway pattern is to paste the *entire* service-account JSON into a variable and read
# it from the environment instead of from disk. If GOOGLE_CREDS_JSON is set, it wins.
GOOGLE_CREDS_JSON = os.environ.get("GOOGLE_CREDS_JSON")

# Same ephemeral-disk problem applies to log output. Default to a local "logs" dir next
# to the script so it at least works out of the box; if these logs need to survive a
# redeploy, mount a Railway Volume and point JSON_LOG_PATH at its mount path.
JSON_LOG_PATH = os.environ.get(
    "JSON_LOG_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "LLM_Json")
)

# Resolve console_worker.py relative to this file, not the process's cwd — Railway's
# start command may launch from a different working directory than you expect.
WORKER_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "console_worker.py")


def get_gspread_client():
    scopes = ["https://www.googleapis.com/auth/spreadsheets"]
    if GOOGLE_CREDS_JSON:
        # Paste the full service-account JSON into the GOOGLE_CREDS_JSON variable
        # (not MASTER_CREDS_FILE — that one is only for a real file path).
        try:
            info = json.loads(GOOGLE_CREDS_JSON)
        except json.JSONDecodeError as e:
            raise RuntimeError(
                "GOOGLE_CREDS_JSON is set but isn't valid JSON. Make sure the Railway "
                "variable contains the raw JSON key file contents, with no extra quoting."
            ) from e
        creds = Credentials.from_service_account_info(info, scopes=scopes)
    elif os.path.exists(credFile):
        creds = Credentials.from_service_account_file(credFile, scopes=scopes)
    else:
        raise RuntimeError(
            "No credentials found: set GOOGLE_CREDS_JSON (paste the full service-account "
            f"JSON) or point MASTER_CREDS_FILE at a real file path. Got credFile={credFile!r}"
        )
    return gspread.authorize(creds)


def parse_master_sheet():
    print("🔄 Connecting to Master Tracking Spreadsheet...", flush=True)
    client = get_gspread_client()
    sheet = client.open_by_key(MASTER_SPREADSHEET_ID).worksheet(MASTER_TAB_NAME)

    records = sheet.get_all_records()
    active_consoles = []

    for idx, row in enumerate(records, start=2):
        api_key = row.get("Gemini API Token") or row.get("gemini api token")
        sheet_id = row.get("Sheet ID") or row.get("sheet id")
        status = str(row.get("Status") or row.get("status")).strip().lower()
        email = str(row.get("Email") or row.get("email") or "Unknown-Email").strip()

        if not api_key or not sheet_id:
            continue

        if status in ["processing", "completed/idle"]:
            print(f"⏩ Skipping Row {idx}: Console marked as '{status}'.", flush=True)
            continue

        active_consoles.append({
            "sheet_id": str(sheet_id).strip(),
            "api_key": str(api_key).strip(),
            "email": email
        })

    return active_consoles


def run_orchestrator():
    print("🚀 Starting Master Multi-Console Engine...", flush=True)
    os.makedirs(JSON_LOG_PATH, exist_ok=True)

    try:
        consoles = parse_master_sheet()
    except Exception as e:
        print(f"❌ Core Error reading master configurations: {e}", flush=True)
        sys.exit(1)

    if not consoles:
        print("❌ Operational Halt: No active Sheet IDs found in Master Sheet configuration.", flush=True)
        return

    print(f"\nFound {len(consoles)} active console rows to monitor. Launching subsystem tasks...", flush=True)
    running_processes = []

    for i, console in enumerate(consoles, start=1):
        sid = console["sheet_id"]
        key = console["api_key"]
        email = console["email"]

        print(f"   [{i}/{len(consoles)}] Spawning task engine for: {sid[:10]}... | Email: {email}", flush=True)

        # sys.executable, not the bare string "python" — Railway's image may only have
        # `python3` on PATH, and using sys.executable guarantees the same interpreter
        # (and installed packages) as this process, no matter what the image looks like.
        proc = subprocess.Popen(
            [sys.executable, WORKER_SCRIPT, sid, key, email, JSON_LOG_PATH]
        )
        running_processes.append(proc)
        time.sleep(2)

    print("\n🌐 Subsystems successfully linked! Monitoring active consoles loop engaged.", flush=True)
    print("Send SIGTERM (or Ctrl+C locally) to close all background instances safely.\n", flush=True)

    def shutdown(signum, frame):
        print(f"\n🛑 Signal {signum} received. Shutting down all background console threads...", flush=True)
        for proc in running_processes:
            try:
                proc.terminate()
            except Exception:
                pass
        # Give children a moment to exit cleanly before the process is killed outright.
        for proc in running_processes:
            try:
                proc.wait(timeout=10)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        print("✅ All running processes successfully disconnected.", flush=True)
        sys.exit(0)

    # Railway sends SIGTERM on redeploys, restarts, and scale-downs — a bare
    # KeyboardInterrupt handler never catches that, so the workers get killed
    # ungracefully. Handle both.
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    while True:
        time.sleep(1)


if __name__ == "__main__":
    run_orchestrator()