# AI Office: stdlib-only Python app, no build step. Mock (offline) mode by default.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 \
    LLM_PROVIDER=mock \
    MOCK_DELAY=0.8 \
    OFFICE_HOST=0.0.0.0 \
    OFFICE_PORT=8000 \
    OFFICE_DB=/data/office.db \
    OFFICE_DATA=/data/files
RUN useradd -m -u 1000 office && mkdir -p /data && chown office /data
WORKDIR /app
# The one runtime dependency (psycopg, only used when DATABASE_URL is a Postgres URL). It was stdlib-only
# until the database moved off the container's own filesystem.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=office office ./office
COPY --chown=office web ./web
COPY --chown=office skills ./skills
USER office
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health')"
CMD ["python", "-m", "office.server"]
