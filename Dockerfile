FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN useradd --create-home appuser && mkdir evaluation && chown appuser:appuser evaluation
COPY run.py policy.md ap_history.csv ./
COPY ap_coder/*.py ap_coder/
COPY ap_coder/web/ ap_coder/web/
COPY specs/rule_catalog.json specs/phase1-signoff.json specs/policy_bindings.json specs/
COPY examples/request.json examples/
USER appuser
ENV HOST=0.0.0.0 AP_CACHE_DIR=/tmp/ap-coder-cache PYTHONUNBUFFERED=1
CMD ["python", "run.py", "serve", "--no-bootstrap"]
