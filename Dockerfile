FROM python:3.12.8-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/src HYPOTHESIS_PROFILE=ci
WORKDIR /app

COPY requirements.lock ./
RUN pip install --no-cache-dir --disable-pip-version-check --require-hashes -r requirements.lock

COPY pyproject.toml ./
COPY configs ./configs
COPY examples ./examples
COPY src ./src
COPY tests ./tests

# Tests first (invariants must hold), then the sample benchmark and report.
# MM_START_EPOCH lets the benchmark subtract time spent on tests: total stays under ~150 s.
CMD ["sh", "-c", "export MM_START_EPOCH=$(date +%s) && pytest -q -p no:cacheprovider && python -m mm all --budget-s 150 --out /app/out"]
