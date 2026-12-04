# Runs on Render (render.yaml) or anywhere: docker run -p 7860:7860 hirelens
# Listens on $PORT when the platform sets it (Render does), else 7860.
# One compute thread: on a CPU-quota'd free instance, a thread per host core is ~10-30x slower.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HIRELENS_MODEL_DIR=/app/models \
    HIRELENS_TRUST_PROXY=1 \
    PORT=7860 \
    HIRELENS_EMBED_THREADS=1 \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    HIRELENS_DB_URL=sqlite:////tmp/hirelens.db

# Non-root user
RUN useradd --create-home --uid 1000 user
WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

# Bake the embedding model into the image: no download at start-up, works without network.
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/app/models')" \
    && chown -R user:user /app/models

COPY --chown=user:user hirelens ./hirelens
COPY --chown=user:user static ./static

USER user
EXPOSE 7860
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/api/health')"
CMD ["sh", "-c", "exec uvicorn hirelens.app:app --host 0.0.0.0 --port \"$PORT\""]
