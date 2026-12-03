FROM python:3.12-slim
WORKDIR /app
COPY src/ src/
RUN pip install --no-cache-dir websockets aiohttp
RUN mkdir -p /data
EXPOSE 8080
CMD ["python", "src/server.py"]
