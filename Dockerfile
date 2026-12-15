FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    RECRUITRAG_ENV=production \
    RECRUITRAG_AUTH_MODE=oidc

WORKDIR /app

RUN groupadd --system recruitrag && useradd --system --gid recruitrag --home-dir /app recruitrag
COPY pyproject.toml README.md alembic.ini ./
COPY migrations ./migrations
COPY src ./src
RUN pip install --no-cache-dir ".[all]"

COPY app.py ./
COPY data ./data
COPY docs ./docs

USER recruitrag
EXPOSE 8000 8501

CMD ["sh", "-c", "alembic upgrade head && uvicorn recruitrag.api:app --host 0.0.0.0 --port 8000"]
