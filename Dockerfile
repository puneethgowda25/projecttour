# ProjectTour container image (Phase 7). Built by Cloud Build via scripts/deploy.sh.
#
# Why each line:
#  - slim base: smaller image = faster cold starts, fewer OS packages to patch.
#  - same Python as local dev (3.13), so the pinned requirements behave the same.
#  - requirements copied first: Docker caches that layer, code changes don't reinstall packages.
#  - only app/ is copied: no scripts, tests, .env or .cache inside the image (.dockerignore too).
#  - non-root user: if the app were ever compromised, it can't change the container's system files.
#  - Cloud Run tells the app which port to use via $PORT; inside a container we must listen on
#    0.0.0.0. Access control is Cloud Run IAM (the service is private), not the bind address.

FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    CACHE_DIR=/tmp/projecttour-cache

WORKDIR /srv
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app/ app/

RUN useradd --system --uid 10001 --no-create-home appuser
USER appuser

EXPOSE 8080
CMD ["sh", "-c", "exec uvicorn --factory app.web.main:create_app --host 0.0.0.0 --port ${PORT:-8080} --no-server-header"]
