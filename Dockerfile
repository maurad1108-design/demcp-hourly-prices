FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
COPY . .
RUN uv venv && uv pip install -e .
CMD ["uv", "run", "hourly.py"]
