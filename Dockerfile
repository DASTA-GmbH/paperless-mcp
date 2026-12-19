FROM python:3.13-slim

LABEL org.opencontainers.image.title="paperless-mcp" \
      org.opencontainers.image.description="MCP server for Paperless-ngx" \
      org.opencontainers.image.source="https://github.com/DASTA-GmbH/paperless-mcp" \
      org.opencontainers.image.url="https://www.dasta-gmbh.de/" \
      org.opencontainers.image.vendor="DASTA GmbH" \
      org.opencontainers.image.licenses="Apache-2.0" \
      io.modelcontextprotocol.server.name="io.github.DASTA-GmbH/paperless-mcp"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install . && useradd --system --uid 10001 --no-create-home mcp

USER mcp
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"

CMD ["paperless-mcp"]
