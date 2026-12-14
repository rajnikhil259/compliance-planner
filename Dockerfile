FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN pip install --no-cache-dir ./client \
    && python -m ingest.extract \
    && python -m ingest.chunk \
    && printf '#!/bin/sh\nexec python -m optimize "$@"\n' > /usr/local/bin/optimize \
    && chmod +x /usr/local/bin/optimize

EXPOSE 8000
# One worker: rate limits and budgets are held in this process's memory.
CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
