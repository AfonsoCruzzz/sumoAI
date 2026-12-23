FROM python:3.12-slim

WORKDIR /app
COPY config.py train_model.py ./
COPY dashboard/ ./dashboard/
COPY dados/ ./dados/

ENV PORT=8080
ENV OUTPUT_DIR=/app/outputs
EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=3s --start-period=3s \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health')" || exit 1

CMD ["python3", "dashboard/app.py"]
