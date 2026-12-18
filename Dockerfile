# FinTrack image: the same artefact for staging and prod (spec.md, «CI/CD»).
# DDL migrations run inside the image at startup (SqliteDatabase.open) before uvicorn
# accepts connections, so the platform health check (/health) only turns green on a migrated DB.

# --- build: wheel from the sources ------------------------------------------------
FROM python:3.12-slim AS build
WORKDIR /src
COPY pyproject.toml README.md ./
COPY src ./src
COPY packages/fintrack-store ./packages/fintrack-store
# Both local projects in one resolve: fintrack's `fintrack-store` dependency is the local one.
RUN pip wheel --no-cache-dir --wheel-dir /wheels ./packages/fintrack-store .

# --- runtime ------------------------------------------------------------------
FROM python:3.12-slim
ARG GIT_SHA=unknown
ENV GIT_SHA=$GIT_SHA \
    FINTRACK_DB_PATH=/data/fintrack.db \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
LABEL org.opencontainers.image.revision=$GIT_SHA

COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir /wheels/*.whl && rm -rf /wheels \
    && useradd --system --uid 10001 --no-create-home app \
    && mkdir -p /data && chown app /data
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

WORKDIR /data
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=4)"]

ENTRYPOINT ["sh", "/usr/local/bin/docker-entrypoint.sh"]
CMD ["uvicorn", "fintrack.main:app", "--host", "0.0.0.0", "--port", "8080"]
