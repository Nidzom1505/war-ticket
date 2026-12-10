# Menggunakan image resmi docker:27-cli (sudah include docker CLI & docker compose v2!)
FROM docker:27-cli

WORKDIR /app

RUN apk add --no-cache python3 py3-pip py3-psutil curl

COPY requirements.txt .
RUN pip3 install --no-cache-dir --break-system-packages -r requirements.txt

COPY autoscaler.py .

CMD ["python3", "autoscaler.py"]
