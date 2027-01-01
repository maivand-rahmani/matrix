FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/
COPY app.py ./
# The container is read-only and writes no .pyc files, so compile them now:
# otherwise every `matrix` command compiles the sources again before it starts.
RUN python3 -m compileall -q src app.py

# Application state lives only in the /data bind mount; compose runs the
# container as the unprivileged deploy:devs (1001:1002) user.
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD ["python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/', timeout=3).read()"]

CMD ["python3", "-m", "matrix_alice", "serve", "--host", "0.0.0.0", "--port", "8080"]
