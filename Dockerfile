# Runtime stage: minimal image with only what's needed
FROM python:3.12-slim
WORKDIR /app
COPY . .
ENTRYPOINT ["python", "usage.py"]