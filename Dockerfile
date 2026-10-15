FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 10001 sentry

# sitecustomize restores a durable SQLite snapshot before bot.py imports any
# module-level SQLite stores.
COPY sitecustomize.py ./
COPY bot.py ./
COPY sentry ./sentry
COPY data ./data
COPY tests ./tests

RUN chown -R sentry:sentry /app
USER sentry

EXPOSE 10000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.getenv('PORT','10000')+'/health', timeout=3).read()" || exit 1

CMD ["python", "bot.py"]
