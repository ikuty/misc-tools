FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install .

RUN useradd --system --uid 10001 app && mkdir /data && chown app /data && chmod 700 /data
USER app

ENV DATA_DIR=/data
CMD ["python", "-m", "google_health_mcp.server", "--transport", "streamable-http"]
