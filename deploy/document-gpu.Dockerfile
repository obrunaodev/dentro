ARG DENTRO_DOCUMENT_BASE=dentro-documents:local
FROM ${DENTRO_DOCUMENT_BASE}
RUN python -m pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cu126 \
    torch==2.14.1+cu126 torchvision==0.29.1+cu126
COPY backend/ /app/backend/
ENV CUDA_VISIBLE_DEVICES=0 DENTRO_LAYOUT_DEVICE=cuda:0 DENTRO_LAYOUT_PERSISTENT=1 \
    DENTRO_LAYOUT_BATCH_PAGES=8
