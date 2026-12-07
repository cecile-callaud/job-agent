FROM python:3.14-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
ENV PORT=8080
CMD ["sh", "-c", "uv run --no-sync uvicorn app:app --host 0.0.0.0 --port $PORT"]
