FROM python:3.12-slim-bookworm AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app HOME=/tmp
WORKDIR /app
RUN mkdir /data && chown 10001:10001 /data

FROM base AS mqtt-deps
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

FROM mqtt-deps AS core
COPY lab ./lab
COPY experiments ./experiments
RUN mkdir -p /opt/model && python -m experiments.bandit \
    --dataset-in experiments/data/bandit_feedback.csv --evaluation-per-profile 100 \
    --dataset-out /opt/model/bandit_feedback.csv \
    --model-out /opt/model/bandit.json > /opt/model/bandit_evaluation.json
USER 10001:10001

FROM mqtt-deps AS ml-deps
COPY requirements-ml.txt .
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -r /var/lib/apt/lists/* && pip install --no-cache-dir -r requirements-ml.txt

FROM ml-deps AS core-ml
COPY --from=core /app/lab ./lab
COPY --from=core /app/experiments ./experiments
COPY --from=core /opt/model/bandit.json /opt/model/bandit.json
COPY --from=core /opt/model/bandit_evaluation.json /opt/model/bandit_evaluation.json
RUN mkdir -p /opt/model && python -m experiments.brain_eval --save-model /opt/model/brain.ubj \
    --json /opt/model/evaluation.json
USER 10001:10001

FROM mqtt-deps AS chronos-deps
ENV HF_HUB_DISABLE_TELEMETRY=1 HF_HUB_DISABLE_XET=1
COPY requirements-chronos.txt .
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.8.0+cpu \
    && pip install --no-cache-dir -r requirements-chronos.txt
RUN python -c "from huggingface_hub import snapshot_download; snapshot_download('autogluon/chronos-2-small', revision='ddec01313e50b6bc58ebaa92ede81bc24a3d9f9a', allow_patterns=['config.json','model.safetensors','README.md'], local_dir='/opt/chronos')"

FROM chronos-deps AS chronos
ENV HF_HUB_OFFLINE=1 LAB_CHRONOS_DIR=/opt/chronos
COPY --from=core /app/lab ./lab
COPY --from=core /app/experiments ./experiments
USER 10001:10001

FROM base AS ui
COPY requirements-ui.txt .
RUN pip install --no-cache-dir -r requirements-ui.txt
COPY lab ./lab
COPY dashboard ./dashboard
COPY .streamlit/config.toml ./.streamlit/config.toml
USER 10001:10001
CMD ["streamlit","run","dashboard/app.py","--server.address=0.0.0.0","--server.port=8501","--server.headless=true","--browser.gatherUsageStats=false","--server.fileWatcherType=none"]

FROM mqtt-deps AS desk
COPY requirements-workshop.txt .
RUN pip install --no-cache-dir -r requirements-workshop.txt
COPY lab/__init__.py lab/contract.py ./lab/
COPY workshop ./workshop
USER 10001:10001
CMD ["python","-m","workshop.server"]
