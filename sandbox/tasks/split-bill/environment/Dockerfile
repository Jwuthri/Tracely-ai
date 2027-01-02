FROM python:3.12-slim-bookworm

RUN apt-get update && apt-get install -y --no-install-recommends git ripgrep tree && rm -rf /var/lib/apt/lists/*
# The check runs without network, so what it needs is installed here.
RUN pip install --no-cache-dir pytest==8.4.2

COPY app /app
WORKDIR /app
