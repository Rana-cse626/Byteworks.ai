FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 BYTEWORKS_DATA_DIR=/app/storage HF_HOME=/app/storage/hf-cache
COPY requirements.txt requirements-ai.txt ./
RUN pip install --no-cache-dir -r requirements-ai.txt && useradd --system --uid 10001 byteworks && mkdir /app/storage && chown byteworks:byteworks /app/storage
COPY . .
USER byteworks
EXPOSE 8000
CMD ["python", "app.py", "run", "--host", "0.0.0.0", "--port", "8000"]
