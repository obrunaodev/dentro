FROM dentro-runtime:local
WORKDIR /opt/catalog
COPY rebuild/catalog/*.py /opt/catalog/
COPY rebuild/catalog/synthetic.json /opt/catalog/synthetic.json
COPY rebuild/accounts /opt/catalog/rebuild/accounts
COPY rebuild/evidence/spool.py /opt/catalog/rebuild/evidence/spool.py
COPY rebuild/storage/verify.py rebuild/storage/fixture.txt /opt/catalog/rebuild/storage/
ENV PYTHONPATH=/opt/catalog PYTHONDONTWRITEBYTECODE=1
CMD ["python", "-m", "uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--limit-concurrency", "8", "--timeout-keep-alive", "2", "--no-access-log"]
