FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --disable-pip-version-check -r backend/requirements.txt

COPY backend/app backend/app
COPY backend/scripts/init_dynamodb_local.py backend/scripts/init_dynamodb_local.py
COPY examples/counterexample.json examples/counterexample.json
USER 10001:10001
EXPOSE 8000

CMD ["python", "-m", "uvicorn", "app.main:app", "--app-dir", "backend", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
