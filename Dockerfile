FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[openai,api,ui]"
COPY app.py ./
COPY data ./data
EXPOSE 8000 8501
# API:  docker run -p 8000:8000 recruitrag
# UI:   docker run -p 8501:8501 recruitrag streamlit run app.py --server.address 0.0.0.0
CMD ["uvicorn", "recruitrag.api:app", "--host", "0.0.0.0", "--port", "8000"]
