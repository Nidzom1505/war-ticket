# ==============================================================================
# TicketWar – Parameterized Microservices Dockerfile (Sesuai Dokumen Bab 3.3)
# Build: docker build --build-arg SERVICE_NAME=auth ./services
# ==============================================================================
FROM python:3.12-slim

ARG SERVICE_NAME=auth
ENV SERVICE_NAME=${SERVICE_NAME}
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app

WORKDIR /app

# Install curl untuk Docker healthcheck (/health setiap 10 detik)
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY . /app/services/

EXPOSE 5000

CMD ["sh", "-c", "if [ \"$SERVICE_NAME\" = \"worker\" ]; then python -m services.worker.app; else gunicorn -w 2 -b 0.0.0.0:5000 --timeout 60 services.${SERVICE_NAME}.app:app; fi"]
