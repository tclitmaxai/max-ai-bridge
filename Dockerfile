FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# cache/ нужна для сессии MAX (main.db).
# История и настройки хранятся в Turso — локальный диск не нужен.
RUN mkdir -p cache

CMD ["python", "main.py"]
