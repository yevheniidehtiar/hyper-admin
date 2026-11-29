FROM python:3.12-slim

WORKDIR /app

# Install uv for fast dependency management
COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

# Copy project files
COPY pyproject.toml uv.lock README.md ./
COPY src/ ./src/
# First-party plugins are uv workspace members (pyproject [tool.uv.workspace]); `uv sync` fails
# without them.
COPY plugins/ ./plugins/
COPY examples/__init__.py ./examples/__init__.py
COPY examples/mysql/ ./examples/mysql/

# The `mysql` extra brings in aiomysql and pymysql (see MYSQL_URL in examples/mysql/main.py);
# uvicorn is a dev dependency of the project, so it is added on its own.
RUN uv sync --frozen --extra mysql && uv pip install "uvicorn>=0.20"

EXPOSE 8000

CMD ["uv", "run", "--no-sync", "uvicorn", "examples.mysql.main:app", "--host", "0.0.0.0", "--port", "8000"]
