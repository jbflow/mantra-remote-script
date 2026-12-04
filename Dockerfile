FROM python:3.11-slim

WORKDIR /app

COPY requirements-test.txt .
RUN pip install --no-cache-dir -r requirements-test.txt

COPY . .

CMD ["sh", "-c", "python -c 'import Live' && python -m pytest --import-mode=importlib --rootdir=tests tests -v"]
