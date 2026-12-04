# ---- dashboard ---------------------------------------------------------------
FROM node:20-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---- API + agent ---------------------------------------------------------------
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git nodejs npm \
    && rm -rf /var/lib/apt/lists/*
# Docker CLI only: the agent launches sibling sandbox containers through the host daemon.
COPY --from=docker:27-cli /usr/local/bin/docker /usr/local/bin/docker
WORKDIR /app
COPY backend/ backend/
COPY benchmarks/ benchmarks/
COPY README.md ./
RUN pip install --no-cache-dir "./backend[redis,postgres]"
COPY --from=web /web/dist frontend/dist
WORKDIR /app/backend
EXPOSE 8000
CMD ["uvicorn", "repodoctor.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
