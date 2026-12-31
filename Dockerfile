FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install .
RUN useradd --create-home app
USER app
EXPOSE 8000
# One image, two roles: `durable serve` (HTTP API) and `durable worker` (runs workflows and activities).
CMD ["durable", "serve"]
