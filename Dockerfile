# Hugging Face Spaces (Docker SDK). Also runs anywhere: docker run -p 7860:7860 hirelens
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HIRELENS_MODEL_DIR=/app/models \
    HIRELENS_TRUST_PROXY=1 \
    HF_HUB_DISABLE_TELEMETRY=1

# Spaces run containers as uid 1000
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
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7860/api/health')"
CMD ["uvicorn", "hirelens.app:app", "--host", "0.0.0.0", "--port", "7860"]
