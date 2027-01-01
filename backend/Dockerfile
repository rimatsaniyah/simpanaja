# Image backend SimpanAja: Python + ffmpeg + yt-dlp
FROM python:3.13-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .

# Jalankan tanpa hak root.
RUN useradd --create-home simpanaja
USER simpanaja

# Railway mengisi $PORT secara otomatis; di VPS dipakai 8000.
CMD ["sh", "-c", "exec uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000}"]
