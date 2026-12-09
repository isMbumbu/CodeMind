FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    TIKTOKEN_CACHE_DIR=/opt/tiktoken
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install -r requirements.txt \
    # Bake the tokenizer into the image so workers never download it at runtime.
    && python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"

COPY alembic.ini .
COPY migrations ./migrations
COPY app ./app

# Untrusted repositories are cloned by this process: never run it as root.
RUN useradd --create-home --uid 10001 codemind && chmod -R a+rX /opt/tiktoken
USER codemind

EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
