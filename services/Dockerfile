# One Dockerfile for all three services. docker-compose.yml passes SERVICE=gateway|orders|inventory.
FROM python:3.13-slim
WORKDIR /app

# Dependencies first, so Docker can reuse this layer when only our code changes.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

ARG SERVICE
COPY common.py .
COPY ${SERVICE}/main.py .

# Don't run as root inside the container.
RUN useradd --create-home appuser
USER appuser

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
