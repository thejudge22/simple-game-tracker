FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8765

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY static ./static
COPY examples ./examples

RUN mkdir -p /app/data

EXPOSE 8765

CMD ["sh", "-c", "uvicorn app.main:app --host ${HOST} --port ${PORT}"]
