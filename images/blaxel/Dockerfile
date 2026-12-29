FROM ghcr.io/blaxel-ai/sandbox:latest AS blaxel
FROM node:22-bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates git curl ripgrep unzip zip fonts-dejavu-core \
    python3 python3-venv python-is-python3 poppler-utils \
    && rm -rf /var/lib/apt/lists/*

RUN npm install --global --no-audit --no-fund \
    @openai/codex@0.180.0 @anthropic-ai/claude-code@2.1.358 \
    && codex --version && claude --version && npm cache clean --force

ENV PATH="/opt/office/bin:${PATH}"
RUN python3 -m venv /opt/office && /opt/office/bin/pip install --no-cache-dir \
    openpyxl XlsxWriter python-docx python-pptx pypdf reportlab Pillow \
    pandas pdfplumber matplotlib

COPY --from=blaxel /sandbox-api /usr/local/bin/sandbox-api
WORKDIR /blaxel
EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/sandbox-api"]
