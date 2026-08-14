import sys
import os
import re
import json
import time
import threading
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed

import gspread
from google.oauth2.service_account import Credentials
from google import genai
from google.genai import types

# Expect Sheet ID, API Key, Email, and JSON Log Path from the Master Script Arguments
if len(sys.argv) < 5:
    print("❌ Error: Missing command line arguments for worker process.", flush=True)
    print("Usage: python console_worker.py <spreadsheet_id> <api_key> <user_email> <json_log_path>", flush=True)
    sys.exit(1)

spreadsheet_id = sys.argv[1]
API_KEY = sys.argv[2]
user_email = sys.argv[3]  # Captured from Col E of Master Sheet
JSON_LOG_PATH = sys.argv[4]  # Base directory where per-sheet log JSON files will be saved

# =========================================================
# CONFIG
# =========================================================
# The worker uses a DIFFERENT service account from master_controller.py (ss.json vs
# cred.json), so it needs its own JSON variable — reusing master_controller's
# GOOGLE_CREDS_JSON would silently authenticate the worker as the wrong account.
#
# On Railway: set WORKER_CREDS_JSON to the full contents of ss.json (or whichever
# key the worker should use). Locally, WORKER_CREDS_FILE still works as before.
WORKER_CREDS_JSON = os.environ.get("WORKER_CREDS_JSON")
credFile = os.environ.get("WORKER_CREDS_FILE", "/home/tracxn-lp-460/Desktop/promptCachingPython/ss.json")
MAX_WORKERS = int(os.environ.get("MAX_WORKERS", "10"))  # concurrent rows per individual sheet

# =========================================================
# CLIENT INITIALIZATIONS
# =========================================================
gemini_client = genai.Client(api_key=API_KEY)

os.makedirs(JSON_LOG_PATH, exist_ok=True)


def get_gspread_client():
    scopes = ["https://www.googleapis.com/auth/spreadsheets"]
    if WORKER_CREDS_JSON:
        try:
            info = json.loads(WORKER_CREDS_JSON)
        except json.JSONDecodeError as e:
            raise RuntimeError(
                "WORKER_CREDS_JSON is set but isn't valid JSON. Paste the raw contents "
                "of the worker's service-account key file, with no extra quoting."
            ) from e
        creds = Credentials.from_service_account_info(info, scopes=scopes)
    elif os.path.exists(credFile):
        creds = Credentials.from_service_account_file(credFile, scopes=scopes)
    else:
        raise RuntimeError(
            "No worker credentials found: set WORKER_CREDS_JSON (paste the full "
            f"service-account JSON) or point WORKER_CREDS_FILE at a real file path. "
            f"Got credFile={credFile!r}"
        )
    return gspread.authorize(creds)


gs_client = get_gspread_client()
lock = threading.Lock()
completed_count = 0


def clean_extract(text):
    text = str(text)
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def createDomainExtractInput(domain, extract, explicit_rule):
    rule_section = f"\nStrict Rule: {explicit_rule}" if explicit_rule else ""
    return f"""Based on the cached system instructions, evaluate the company.

    Domain: {domain}\n\nExtracts:\n{extract}\n

    Output Rule:\n{rule_section}"""


def create_prompt_cache(model, prompt, cache_hours):
    raw_expire = datetime.now(timezone.utc) + timedelta(hours=cache_hours)
    expire_time = raw_expire.replace(microsecond=0)
    cached_content = gemini_client.caches.create(
        model=model,
        config=types.CreateCachedContentConfig(
            display_name="omi_prompt_cache",
            system_instruction=prompt,
            expire_time=expire_time
        )
    )
    return cached_content.name


def save_sheet_log(total_rows, log_entries):
    """
    Saves the log of a finished console/sheet run to a JSON file immediately,
    organized date-wise, and named using the sheet id (first 6 chars) + row count.
    e.g. /json_log_path/2026-07-01/1-b76P_250.json
    """
    try:
        date_str = datetime.now().strftime("%Y-%m-%d")
        date_folder = os.path.join(JSON_LOG_PATH, date_str)
        os.makedirs(date_folder, exist_ok=True)

        filename = f"{spreadsheet_id[:6]}_{total_rows}.json"
        filepath = os.path.join(date_folder, filename)

        log_data = {
            "spreadsheet_id": spreadsheet_id,
            "date": date_str,
            "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "total_rows": total_rows,
            "completed": len(log_entries),
            "logs": log_entries
        }

        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(log_data, f, indent=2, ensure_ascii=False)

        print(f"📁 [{spreadsheet_id[:6]}...] Log saved -> {filepath}", flush=True)
        return filepath
    except Exception as e:
        print(f"⚠️ [{spreadsheet_id[:6]}...] Could not save log file: {e}", flush=True)
        return None


def process_row(idx, row, model, cache_id, provider, total_rows, cache_hours, explicit_rule, log_entries):
    global completed_count
    try:
        if len(row) < 2: return idx, ["ERROR: Incomplete row"], None
        domain, extracts = row[0], row[1]
        if not domain or not extracts: return idx, ["ERROR: Empty row"], None

        cleaned_extract = clean_extract(extracts)
        user_prompt = createDomainExtractInput(domain, cleaned_extract, explicit_rule)

        response = gemini_client.models.generate_content(
            model=model, contents=user_prompt,
            config=types.GenerateContentConfig(temperature=0.0, cached_content=cache_id)
        )

        if not response.candidates:
            response_text = "Blocked: Safety Filter"
            it, ot, tt, tot_t, ct, vt = 0, 0, 0, 0, 0, 0
        else:
            response_text = response.text.strip()
            usage = response.usage_metadata
            it = getattr(usage, "prompt_token_count", 0) or 0
            ot = getattr(usage, "candidates_token_count", 0) or 0
            ct = getattr(usage, "cached_content_token_count", 0) or 0

            vt = max(0, it - ct)

            tt = getattr(usage, "total_thought_tokens", None)
            tot_t = getattr(usage, "total_token_count", None)

            if tt is None and tot_t is not None:
                tt = max(0, tot_t - it - ot)

            tt = tt or 0

        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        original_usage = [timestamp, user_email, provider, model, domain, cache_id, cache_hours, ct, vt, ot, tt, tot_t]

        with lock:
            completed_count += 1
            status = "❌" if ("ERROR" in response_text or "Blocked" in response_text) else "✅"
            log_line = f"[{spreadsheet_id[:6]}...] {status} [{completed_count}/{total_rows}] {domain} - {response_text}"
            print(log_line, flush=True)
            log_entries.append(log_line)

        return idx, [response_text], original_usage
    except Exception as e:
        with lock:
            completed_count += 1
            domain_label = row[0] if row and len(row) >= 1 and row[0] else "UNKNOWN"
            log_line = f"[{spreadsheet_id[:6]}...] ❌ [{completed_count}/{total_rows}] {domain_label} - ERROR: {str(e)}"
            print(log_line, flush=True)
            log_entries.append(log_line)
        return idx, [f"ERROR: {str(e)}"], None


def doSomething(spreadsheet):
    global completed_count
    try:
        completed_count = 0
        promptSheet = spreadsheet.worksheet("Prompt Sheet")
        LLM_Sheet = spreadsheet.worksheet("Console - Python Caching")
        usage_sheet = spreadsheet.worksheet("AI Usage DB")

        config_range = promptSheet.get_values("B1:B7")

        def get_config_val(row_idx):
            try:
                if row_idx < len(config_range) and len(config_range[row_idx]) > 0:
                    val = config_range[row_idx][0]
                    return val if str(val).strip() else None
            except:
                pass
            return None

        provider = get_config_val(0) or "Gemini"
        model = get_config_val(1) or "gemini-3-flash-preview"
        prompt = get_config_val(3)
        cache_hours = float(get_config_val(4) or 1)
        explicitRule = get_config_val(6)

        if not prompt: raise ValueError("Prompt missing cell B4")

        LLM_Sheet.update([["Processing"]], "E2")
        cache_id = create_prompt_cache(model=model, prompt=prompt, cache_hours=cache_hours)

        domainsAndExtracts = LLM_Sheet.get("A5:B")
        domainsAndExtracts = [r for r in domainsAndExtracts if len(r) >= 2 and str(r[0]).strip() and str(r[1]).strip()]

        if not domainsAndExtracts:
            LLM_Sheet.update([["Completed/Idle"]], "E2")
            return

        total_rows = len(domainsAndExtracts)
        responses = [None] * total_rows
        usageList = [None] * total_rows
        log_entries = []

        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            futures = [
                executor.submit(process_row, idx, row, model, cache_id, provider, total_rows, cache_hours, explicitRule,
                                log_entries) for idx, row in
                enumerate(domainsAndExtracts, start=5)]
            for future in as_completed(futures):
                idx, response_data, usage_data = future.result()
                responses[idx - 5] = response_data
                usageList[idx - 5] = usage_data

        # Console has finished processing all rows for this sheet -> save the log immediately,
        # BEFORE writing anything back to the sheet.
        save_sheet_log(total_rows, log_entries)

        usageList = [u for u in usageList if u is not None]
        LLM_Sheet.update(responses, f"D5:D{len(responses) + 4}")

        if usageList:
            try:
                usage_sheet.append_rows(usageList)
            except Exception as e:
                print(f"Could not append logs: {e}", flush=True)

        LLM_Sheet.update([["Completed/Idle"]], "E2")
    except Exception as e:
        print(f"❌ Error executing Console [{spreadsheet_id[:6]}...]: {e}", flush=True)


def checkStatus():
    global gs_client
    try:
        spreadsheet = gs_client.open_by_key(spreadsheet_id)
        LLM_Sheet = spreadsheet.worksheet("Console - Python Caching")
        status_cell = LLM_Sheet.acell("E2").value
        status = str(status_cell).strip().lower() if status_cell else ""

        if status == "need to run":
            doSomething(spreadsheet)
    except Exception as e:
        try:
            gs_client = get_gspread_client()
        except:
            pass


if __name__ == "__main__":
    while True:
        checkStatus()
        time.sleep(120)