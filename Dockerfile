# Runtime for generation and benchmarks. The repository is bind-mounted at /work,
# so code edits are picked up without rebuilding (editable install).
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /work
RUN pip install h3 numpy pyarrow certifi pytest "psycopg[binary]"
COPY pyproject.toml ./
COPY src ./src
RUN pip install -e . --no-deps
CMD ["sleep", "infinity"]
