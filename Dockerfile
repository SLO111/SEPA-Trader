# Stage 1: build the frontend as a static site
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# The API is on the same domain, so use a relative URL
ENV NEXT_PUBLIC_API_URL=""
RUN npm run build

# Stage 2: the Python server that serves both the API and the frontend
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY backend/requirements.txt backend/requirements-news.txt ./
RUN pip install --no-cache-dir -r requirements.txt
# vnicornAI's news reader (FinBERT): only on servers built with NEWS_MODEL=1 (Oracle); the model is baked into the image
# so it never downloads at runtime. Elsewhere news tone falls back to a financial word list.
ARG NEWS_MODEL=0
ENV HF_HOME=/opt/hf
# A failed download never breaks the deploy: the app then uses the word list.
RUN if [ "$NEWS_MODEL" = "1" ]; then \
      ( pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu && \
        pip install --no-cache-dir -r requirements-news.txt && \
        python -c "from transformers import AutoTokenizer, AutoModelForSequenceClassification as M; AutoTokenizer.from_pretrained('ProsusAI/finbert'); M.from_pretrained('ProsusAI/finbert')" \
      ) || (echo "FinBERT not installed: news tone uses the word list" && pip uninstall -y transformers >/dev/null 2>&1; true); \
    fi
COPY backend/ ./
COPY --from=web /web/out ./static
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
