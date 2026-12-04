FROM python:3.12.8-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/src MPLBACKEND=Agg HYPOTHESIS_PROFILE=ci
WORKDIR /app

COPY requirements.lock ./
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.lock

COPY pyproject.toml ./
COPY configs ./configs
COPY src ./src
COPY tests ./tests

# Tests first (invariants must hold), then the sample benchmark and report.
CMD ["sh", "-c", "pytest -q -p no:cacheprovider && python -m mm all --budget-s 60 --out /app/out"]
