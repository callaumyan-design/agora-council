FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AGORA_HOST=0.0.0.0 \
    AGORA_PORT=8000 \
    AGORA_DATA_DIR=/app/data

COPY pyproject.toml README.md ./
COPY agora ./agora
COPY static ./static

RUN pip install --no-cache-dir . && mkdir -p /app/data

EXPOSE 8000

VOLUME ["/app/data"]

CMD ["uvicorn", "agora.main:app", "--host", "0.0.0.0", "--port", "8000"]
