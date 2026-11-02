ARG DENTRO_BROWSER_BASE=dentro-runtime:local
FROM ${DENTRO_BROWSER_BASE}
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
RUN pip install --no-cache-dir playwright==1.64.1 \
    && playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/*
COPY tools/benchmark_browser.py /app/benchmark_browser.py
COPY backend/ /app/backend/
USER 10001:10001
ENV HOME=/tmp
CMD ["uvicorn", "app.browser_service:app", "--host", "0.0.0.0", "--port", "8003"]
