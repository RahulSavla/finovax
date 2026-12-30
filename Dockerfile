FROM node:22-bookworm-slim AS web
WORKDIR /web
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ .
RUN npm run build

FROM python:3.11-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/srv/backend FINOVAX_ENV=production UPLOAD_DIR=/storage/uploads EMBEDDING_PROVIDER=local HF_HOME=/opt/model
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu "torch>=2.6,<3" && pip install --no-cache-dir -r /tmp/requirements.txt
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2')"
ENV HF_HUB_OFFLINE=1
COPY backend/app /srv/backend/app
COPY data/sample_documents/assets/finovax_report_banner.jpg /srv/data/sample_documents/assets/
COPY --from=web /web/dist /srv/frontend/dist
RUN useradd -m -u 10001 finovax && mkdir /storage && chown finovax:finovax /storage
WORKDIR /storage
USER finovax
EXPOSE 8001
CMD ["sh","-c","exec python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8001} --no-access-log"]
