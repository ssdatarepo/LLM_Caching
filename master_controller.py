
import sys
print("Python executable:", sys.executable)
print("Python version:", sys.version)

import os
import sys
import time
import subprocess
import gspread
from google.oauth2.service_account import Credentials

# =========================================================``
# CONFIG FOR MASTER SHEET
# =========================================================
# Each value falls back to the original hard-coded path, so on the machine this was
# written for nothing changes. In a container those paths do not exist, so every one is
# overridable by an environment variable.
MASTER_SPREADSHEET_ID = os.environ.get("MASTER_SPREADSHEET_ID", "1BXg6CVPdBRfVuTXU0psoBwLUYKsOkOvZOtQX9gZ8DIA")
MASTER_TAB_NAME       = os.environ.get("MASTER_TAB_NAME", "LLM Consoles")
credFile              = os.environ.get("MASTER_CREDS_FILE", "/home/tracxn-lp-460/Desktop/promptCachingPython/cred.json")
# A container filesystem is ephemeral: anything written here is lost on every redeploy
# and restart. Point JSON_LOG_PATH at a mounted volume if these logs must survive.
JSON_LOG_PATH         = os.environ.get("JSON_LOG_PATH", "/home/tracxn-lp-460/Desktop/LLM_Json")

def get_gspread_client():
    scopes = ["https://www.googleapis.com/auth/spreadsheets"]
    creds = Credentials.from_service_account_file(credFile, scopes=scopes)
    return gspread.authorize(creds)

def parse_master_sheet():
    print("🔄 Connecting to Master Tracking Spreadsheet...")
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
            print(f"⏩ Skipping Row {idx}: Console marked as '{status}'.")
            continue
            
        active_consoles.append({
            "sheet_id": str(sheet_id).strip(),
            "api_key": str(api_key).strip(),
            "email": email
        })
        
    return active_consoles

def run_orchestrator():
    print("🚀 Starting Master Multi-Console Engine...")
    try:
        consoles = parse_master_sheet()
    except Exception as e:
        print(f"❌ Core Error reading master configurations: {e}")
        sys.exit(1)
        
    if not consoles:
        print("❌ Operational Halt: No active Sheet IDs found in Master Sheet configuration.")
        return

    print(f"\nFound {len(consoles)} active console rows to monitor. Launching subsystem tasks...")
    running_processes = []
    
    for i, console in enumerate(consoles, start=1):
        sid = console["sheet_id"]
        key = console["api_key"]
        email = console["email"]
        
        print(f"   [{i}/{len(consoles)}] Spawning task engine for: {sid[:10]}... | Email: {email}")
        
        proc = subprocess.Popen(["python", "console_worker.py", sid, key, email,JSON_LOG_PATH])
        running_processes.append(proc)
        time.sleep(2)
        
    print("\n🌐 Subsystems successfully linked! Monitoring active consoles loop engaged.")
    print("Press Ctrl+C inside this window to close all background instances safely.\n")

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n🛑 Termination command registered. Shutting down all background console threads...")
        for proc in running_processes:
            try: proc.terminate()
            except: pass
        print("✅ All running processes successfully disconnected.")
        sys.exit(0)

if __name__ == "__main__":
    run_orchestrator()
    