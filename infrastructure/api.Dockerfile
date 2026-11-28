FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY backend/requirements.txt backend/mlflow-requirements.txt ./backend/
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends git libgomp1 \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir -r backend/requirements.txt -r backend/mlflow-requirements.txt \
    && useradd --create-home appuser \
    && install -d -o appuser -g appuser /home/appuser/jobs
COPY backend ./backend
COPY alembic.ini .
COPY data-processing/reference ./data-processing/reference
COPY machine-learning/ci-training.json ./machine-learning/ci-training.json
USER appuser
EXPOSE 8000
CMD ["python", "-m", "backend"]
