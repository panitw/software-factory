FROM python:3.12-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY model_proxy.py /opt/factory/model_proxy.py
COPY codex_entry.py /opt/factory/codex_entry.py

FROM node:22-bookworm-slim AS codex-install
ARG CODEX_VERSION=0.171.0
RUN npm install --prefix /opt/codex @openai/codex@${CODEX_VERSION}

FROM runtime AS agent
COPY --from=codex-install /usr/local/bin/node /usr/local/bin/node
COPY --from=codex-install /opt/codex /opt/codex
