ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}
COPY bin/ /opt/ollama/bin/
COPY lib/ /opt/ollama/lib/
ENV PATH=/opt/ollama/bin:$PATH LD_LIBRARY_PATH=/opt/ollama/lib/ollama
ENTRYPOINT ["/opt/ollama/bin/ollama"]
CMD ["serve"]
