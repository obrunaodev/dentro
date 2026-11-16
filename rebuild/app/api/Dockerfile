# Installed, approved dependencies; no registry or package downloads.
FROM dentro-runtime:local
WORKDIR /opt/rebuild
COPY main.py /opt/rebuild/main.py
ENV PYTHONPATH=/opt/rebuild PYTHONDONTWRITEBYTECODE=1
CMD ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--limit-concurrency", "8", "--timeout-keep-alive", "2", "--no-access-log"]
