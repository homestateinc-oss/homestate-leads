FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
COPY homestate ./homestate
COPY config ./config
RUN pip install --no-cache-dir ".[postgres,ai]"
ENV PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["sh", "-c", "homestate init-db && homestate serve --host 0.0.0.0 --port ${PORT:-8000}"]
