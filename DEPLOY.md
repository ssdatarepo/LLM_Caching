# Deploying LLM_Caching to Railway

One Railway service runs `master_controller.py`. It reads the master sheet and spawns a
`console_worker.py` **child process per active console row**, then supervises them. Workers
are not separate Railway services — they live inside this one container.

```
Railway service
└── master_controller.py          reads "LLM Consoles" tab
    ├── console_worker.py  <sheet_id_1> <api_key_1> <email_1> <log_path>
    ├── console_worker.py  <sheet_id_2> <api_key_2> <email_2> <log_path>
    └── ...                        one per active row, polling every 120s
```

---

## 1. Push to GitHub

From this folder:

```bash
git init
git add .
git commit -m "LLM caching orchestrator: containerised for Railway"
git branch -M main
git remote add origin https://github.com/<ORG>/<REPO>.git
git push -u origin main
```

`.gitignore` already excludes `cred.json`, `ss.json`, `*creds*.json` and `secrets/`.
**Check `git status` before the first commit** — a service-account key committed once stays
in git history even after you delete the file, and the only real fix is rotating the key.

## 2. Create the Railway service

New Project → **Deploy from GitHub repo** → pick the repo.

Railway sees the `Dockerfile` and uses it (`railway.toml` pins `builder = "dockerfile"`),
so there is no build config to set.

If the repo does not appear in the picker, Railway's GitHub App has no access to that
account: **Configure GitHub App** → select the account → grant the repo → **Refresh**.

## 3. Variables

Railway → the service → **Variables** → **Raw Editor**:

| Variable | Required | Value |
|---|---|---|
| `MASTER_CREDS_JSON` | **yes** | entire contents of the master service-account JSON, one line |
| `WORKER_CREDS_JSON` | only if the worker uses a different account | entire contents of `ss.json` |
| `MASTER_SPREADSHEET_ID` | no | defaults to the ID already in the code |
| `MASTER_TAB_NAME` | no | defaults to `LLM Consoles` |
| `MAX_WORKERS` | no | concurrent rows per sheet, default `10` |
| `JSON_LOG_PATH` | no | defaults to `/app/LLM_Json` |

The original scripts used **two different service accounts** — `cred.json` for the master and
`ss.json` for the workers. If one account can reach every sheet, set `MASTER_CREDS_JSON`
only; the entrypoint points the worker at the same file.

To get the JSON onto one line:

```bash
python3 -c "import json;print(json.dumps(json.load(open('cred.json'))))"
```

Share every sheet (master + each console sheet) with the service-account email, as Editor.

## 4. Settings

- **Restart Policy: `On Failure`.** `master_controller` is meant to run forever, so a restart
  on crash is right — but it must not be restarted after a clean exit.
- **No cron schedule.** This is a long-running supervisor, not a scheduled job.
- **Volume (optional):** workers write JSON logs to `JSON_LOG_PATH`. A container filesystem
  is wiped on every redeploy and restart, so mount a volume at `/app/LLM_Json` if those logs
  need to survive. Without one they are debug output only.

## 5. Verify

Deploy logs should show, in order:

```
boot: master creds=/app/secrets/master.json  worker creds=...  logs=/app/LLM_Json
🚀 Starting Master Multi-Console Engine...
🔄 Connecting to Master Tracking Spreadsheet...
Found N active console rows to monitor. Launching subsystem tasks...
   [1/N] Spawning task engine for: 1BXg6CVPd... | Email: ...
🌐 Subsystems successfully linked! Monitoring active consoles loop engaged.
```

| Symptom | Cause |
|---|---|
| `FATAL: no master service-account key` | `MASTER_CREDS_JSON` unset or empty |
| `Service account info was not in the expected format` | JSON truncated — paste the whole file |
| `No active Sheet IDs found` | every row's Status is `processing` / `completed/idle`, or the sheet is not shared with the service account |
| Container exits straight after "No active Sheet IDs" | expected — `run_orchestrator()` returns when there is nothing to do, and the process ends |

That last one matters: with **zero** active rows the process exits cleanly rather than waiting
for work to appear. With `On Failure` Railway will not restart it, so the service just stops.
If it should stay up and wait for rows to become active, `run_orchestrator()` needs a retry
loop around `parse_master_sheet()` — it does not have one today.

---

## Local run is unchanged

Every path now reads from an environment variable **falling back to the original hard-coded
path**, so running `python master_controller.py` on the original machine behaves exactly as
before. Nothing about the existing setup needs to change.

## Test the image locally before pushing

```bash
docker build -t llm-caching .
docker run --rm -e MASTER_CREDS_JSON="$(python3 -c "import json;print(json.dumps(json.load(open('cred.json'))))")" llm-caching
```
