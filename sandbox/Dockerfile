# CPU-only sandbox for agent-written training code. No torch, no GPU libraries.
# Build:  docker build -t rsi-sandbox:latest sandbox
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2

RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir \
      "scikit-learn==1.7.*" "lightgbm==4.6.*" "xgboost-cpu==3.0.*" \
      "pandas==2.3.*" "numpy==2.*" "joblib==1.5.*" "scipy==1.16.*"

# Unprivileged user; /work is the only writable place besides /tmp (tmpfs at run time).
RUN useradd --create-home --uid 10001 agent
WORKDIR /work
COPY --chown=root:root predict_entry.py /opt/rsi/predict_entry.py
USER agent

CMD ["python", "--version"]
