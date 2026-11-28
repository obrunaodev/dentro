FROM dentro-runtime:local
WORKDIR /opt/catalog
COPY rebuild/catalog/*.py /opt/catalog/
COPY rebuild/catalog/pilot.json /opt/catalog/pilot.json
COPY rebuild/catalog/synthetic.json /opt/catalog/synthetic.json
COPY rebuild/events/act_snapshots_evidence.py /opt/catalog/rebuild/events/act_snapshots_evidence.py
COPY rebuild/events/lifecycle_document_scope.py /opt/catalog/rebuild/events/lifecycle_document_scope.py
COPY rebuild/events/reviewed_notice_proof.py /opt/catalog/rebuild/events/reviewed_notice_proof.py
COPY rebuild/events/homologation_scope.py /opt/catalog/rebuild/events/homologation_scope.py
COPY rebuild/blind/handoff_html.py /opt/catalog/rebuild/blind/handoff_html.py
COPY rebuild/listings/dossier_analysis.py /opt/catalog/rebuild/listings/dossier_analysis.py
COPY rebuild/events/historical_it_evidence.py /opt/catalog/rebuild/events/historical_it_evidence.py
COPY rebuild/events/gazette_correction.py /opt/catalog/rebuild/events/gazette_correction.py
COPY rebuild/core/*.py /opt/catalog/rebuild/core/
COPY rebuild/delivery/*.py /opt/catalog/rebuild/delivery/
COPY rebuild/institutions/source.py /opt/catalog/rebuild/institutions/source.py
COPY rebuild/accounts /opt/catalog/rebuild/accounts
COPY rebuild/evidence/spool.py rebuild/evidence/storage.py /opt/catalog/rebuild/evidence/
COPY rebuild/storage/verify.py rebuild/storage/fixture.txt /opt/catalog/rebuild/storage/
ENV PYTHONPATH=/opt/catalog PYTHONDONTWRITEBYTECODE=1
CMD ["python", "-m", "uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--limit-concurrency", "8", "--timeout-keep-alive", "2", "--no-access-log"]
