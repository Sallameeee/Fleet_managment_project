FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# An Arabic-capable font for the emailed / downloaded PDF reports (pdf_text.py).
RUN apt-get update  && apt-get install -y --no-install-recommends fonts-dejavu-core  && rm -rf /var/lib/apt/lists/*

# Keep dependency installation cached until requirements change.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . ./

# Cloud Run sets PORT at runtime (normally 8080). No credentials are copied into
# this image; provide SUPABASE_* through Cloud Run environment variables/secrets.
EXPOSE 8080 
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port \"${PORT:-8080}\""]
