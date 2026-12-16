FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

RUN useradd --uid 10001 --user-group --no-create-home --no-log-init app \
    && install -d -o app -g app /var/lib/mail-arrival

COPY . .

USER app
EXPOSE 8001
CMD ["python", "app.py"]
