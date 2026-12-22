FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOST=0.0.0.0 \
    PORT=8000 \
    TECHNION_MCP_DB=/data/users.db \
    TECHNION_MCP_EXTENSION_DIR=/app/extension

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
COPY extension ./extension
RUN pip install ".[hosted]" \
    && useradd --uid 10001 --no-create-home app \
    && mkdir /data && chown app /data

# TECHNION_MCP_SECRET_KEY and TECHNION_MCP_PUBLIC_URL must be provided at run time (never baked in).
USER app
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s \
    CMD python -c "import os,urllib.request as u; u.urlopen('http://127.0.0.1:%s/healthz' % os.environ['PORT'], timeout=4)"
CMD ["technion-mcp-hosted"]
