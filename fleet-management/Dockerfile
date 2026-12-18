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

# PORT defaults to 8080. No credentials are copied into this image: provide
# SUPABASE_* (and DATABASE_URL for migrate.py) as environment variables.
ARG APP_VERSION=dev
ARG GIT_SHA=
ENV APP_VERSION=$APP_VERSION \
    GIT_SHA=$GIT_SHA
LABEL org.opencontainers.image.version=$APP_VERSION

# Compile every module now, as root: a syntax error fails the build, and the
# unprivileged user below never needs to write __pycache__ into /app.
RUN python -m compileall -q .

# Run as an unprivileged user, not root.
RUN useradd --system --uid 10001 --no-create-home app
USER app

EXPOSE 8080
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port \"${PORT:-8080}\""]
