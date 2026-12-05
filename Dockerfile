# Multi-stage deterministic production image (< 350 MB)
FROM python:3.13-slim-bookworm AS builder

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

RUN pip install --no-cache-dir uv==0.13.13

COPY pyproject.toml uv.lock README.md ./
COPY src/ ./src/

# Lockfile includes pytest & hypothesis in [project.dependencies] so the container runs full invariant verification
RUN uv sync --locked --no-editable


FROM python:3.13-slim-bookworm AS runtime

WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY --from=builder /app/.venv /app/.venv
COPY pyproject.toml README.md ./
COPY src/ ./src/
COPY tests/ ./tests/

RUN mkdir -p /app/reports

EXPOSE 8000

ENTRYPOINT ["python", "-m", "src.main"]
CMD ["run"]
