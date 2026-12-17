FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app.py main.py ./
COPY src ./src
COPY web ./web

# Run as a normal user; the job cache (.cache) is written inside /app
RUN useradd --create-home scout && chown -R scout /app
USER scout

EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
