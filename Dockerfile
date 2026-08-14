FROM python:3.12-slim

# Unbuffered stdout, or Railway's log view stays empty for minutes at a time — this app
# prints its progress and nothing else, so buffered output looks like a hung container.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Dependencies first, as their own layer: application code changes on every push, the
# dependency list almost never does, so this keeps rebuilds to a few seconds.
COPY requirments.txt .
RUN pip install --no-cache-dir -r requirments.txt

COPY . .

# Credentials arrive as JSON strings in env vars, never as files in the image. entrypoint.sh
# writes them to disk at boot. A service-account key committed to the repo is readable by
# anyone with repo access and stays in git history after deletion.
RUN chmod +x /app/entrypoint.sh

# Logs default to a path inside the container. Mount a Railway volume here if they must
# outlive a redeploy — otherwise every restart starts with an empty directory.
ENV JSON_LOG_PATH=/app/LLM_Json

ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["python", "master_controller.py"]
