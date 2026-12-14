FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN useradd --create-home appuser
COPY --chown=appuser:appuser . .
USER appuser
ENV HOST=0.0.0.0 AP_CACHE_DIR=/tmp/ap-coder-cache PYTHONUNBUFFERED=1
CMD ["python", "run.py", "serve", "--no-bootstrap"]
