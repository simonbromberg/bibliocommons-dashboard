FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 TZ=America/Toronto
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Copy only the app files, never config.toml (it holds your PINs; it is mounted at runtime).
COPY parsing.py http_transport.py client.py config.py service.py server.py index.html favicon.svg favicon-32.png apple-touch-icon.png ./
EXPOSE 8787
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/healthz', timeout=3)"
CMD ["python", "server.py", "--config", "/config/config.toml", "--host", "0.0.0.0", "--port", "8787"]
