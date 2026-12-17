FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

FROM base AS test
COPY app.py .
COPY templates/ templates/
COPY static/ static/
COPY tests/ tests/
CMD ["python", "-m", "unittest", "discover", "-s", "tests", "-v"]

FROM base AS runtime
ARG APP_VERSION=local-dev
ENV APP_VERSION=${APP_VERSION} DATABASE_PATH=/app/data/campusfix.db
RUN groupadd --system app && useradd --system -g app --no-create-home app \
    && mkdir -p /app/data && chown app:app /app/data
COPY --chown=app:app app.py .
COPY --chown=app:app templates/ templates/
COPY --chown=app:app static/ static/
USER app
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).read()"]
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "4", "--access-logfile", "-", "app:create_app()"]
