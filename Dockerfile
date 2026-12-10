FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    DATA_DIR=/app/data/input \
    DATABASE_PATH=/app/state/drone_analytics.sqlite3

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
COPY main.py ./main.py
COPY data/input ./data/input
RUN pip install --no-cache-dir . && mkdir -p /app/state

EXPOSE 8501
VOLUME ["/app/state"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=3)"

CMD ["streamlit", "run", "main.py", "--server.address=0.0.0.0", "--server.port=8501"]
