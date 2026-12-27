FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    RECRUITRAG_ENV=production \
    RECRUITRAG_AUTH_MODE=oidc

WORKDIR /app

RUN groupadd --system recruitrag && useradd --system --gid recruitrag --home-dir /app recruitrag
COPY pyproject.toml README.md alembic.ini ./
# The product needs no test tools or Streamlit; the legacy service asks for "ui" too.
ARG EXTRAS=openai,api,postgres
# Dependencies are installed before the code, so a code change does not download them again.
RUN mkdir -p src/recruitrag && touch src/recruitrag/__init__.py \
  && pip install --no-cache-dir ".[$EXTRAS]" && rm -rf src build
COPY migrations ./migrations
COPY src ./src
RUN pip install --no-cache-dir --no-deps --force-reinstall .

COPY app.py ./
COPY data ./data
COPY docs ./docs

USER recruitrag
EXPOSE 8000 8501

CMD ["sh", "-c", "alembic upgrade head && uvicorn recruitrag.api:app --host 0.0.0.0 --port 8000"]
