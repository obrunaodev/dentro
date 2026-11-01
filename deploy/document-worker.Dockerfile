ARG DENTRO_BASE_IMAGE=dentro-runtime:local
FROM ${DENTRO_BASE_IMAGE}
RUN python -m pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu \
    torch==2.15.0+cpu torchvision==0.29.2+cpu
RUN python -m pip install --no-cache-dir docling==2.145.0
ENV CUDA_VISIBLE_DEVICES="" OMP_NUM_THREADS=2 HF_HUB_OFFLINE=1 \
    DOCLING_ARTIFACTS_PATH=/models DENTRO_PDF_LAYOUT=1
