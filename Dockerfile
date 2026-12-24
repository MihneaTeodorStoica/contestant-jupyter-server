FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS proxy-base

# Both hashed exports are derived from uv.lock at build time.
FROM proxy-base AS requirements
COPY --from=ghcr.io/astral-sh/uv:0.11.15@sha256:e590846f4776907b254ac0f44b5b380347af5d90d668138ca7938d1b0c2f98d3 /uv /usr/local/bin/uv
WORKDIR /src
COPY pyproject.toml uv.lock ./
RUN uv export --offline --locked --no-dev --no-emit-project -o /tmp/base.txt > /dev/null && \
    uv export --offline --locked --no-dev --no-emit-project --extra notebook -o /tmp/notebook.txt > /dev/null

# Both targets use the same CPython ABI. Normalize mtimes so independent
# release jobs produce the same layer even when they install at different times.
FROM proxy-base AS ml
COPY --from=requirements /tmp/base.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --no-compile --timeout 600 --retries 10 --prefer-binary \
      --root=/payload --ignore-installed --require-hashes -r /tmp/requirements.txt && \
    find /payload -exec touch -h -d @0 {} +

FROM proxy-base AS nsjail-builder
ARG NSJAIL_VERSION=3.6
RUN apt-get update && apt-get install -y --no-install-recommends \
      autoconf \
      bison \
      ca-certificates \
      flex \
      gcc \
      g++ \
      git \
      libnl-route-3-dev \
      libprotobuf-dev \
      libtool \
      make \
      pkg-config \
      protobuf-compiler \
    && git clone --depth 1 --branch "${NSJAIL_VERSION}" \
      https://github.com/google/nsjail.git /tmp/nsjail \
    && make -C /tmp/nsjail -j"$(nproc)" \
    && install -m 0755 /tmp/nsjail/nsjail /usr/local/bin/nsjail \
    && rm -rf /tmp/nsjail /var/lib/apt/lists/*

FROM proxy-base AS proxy
COPY --link --from=ml /payload/ /
ENV PYTHONDONTWRITEBYTECODE=1
ARG VCS_REF=unknown
ARG RUNTIME_VERSION=unknown
LABEL org.opencontainers.image.source="https://github.com/MihneaTeodorStoica/contestant-jupyter-server" \
      org.opencontainers.image.version="${RUNTIME_VERSION}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.licenses="AGPL-3.0-only"

WORKDIR /app

COPY --from=nsjail-builder /usr/local/bin/nsjail /usr/local/bin/nsjail
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates \
      libgomp1 \
      libnl-route-3-200 \
      libprotobuf32t64 \
    && rm -rf /var/lib/apt/lists/* \
    && nsjail --help >/dev/null

COPY pyproject.toml README.md LICENSE /tmp/nitro-contestant-runtime/
RUN pip install --no-cache-dir --no-compile --no-deps --no-build-isolation \
      /tmp/nitro-contestant-runtime

COPY submission-proxy/*.py ./

RUN mkdir -p /var/cache/proxy
ENV PROXY_CACHE_ROOT=/var/cache/proxy

EXPOSE 9000
CMD ["python", "proxy_server.py"]

FROM node:22-bookworm-slim AS node
FROM quay.io/jupyter/base-notebook:python-3.12@sha256:8370819f642e83d0ca9c7f26c6e60580a920a69af80607888723b1784f6b1232 AS extension
USER root
COPY --from=node /usr/local/ /usr/local/
ENV PATH="/usr/local/bin:${PATH}"
WORKDIR /tmp/submit-judge-extension
COPY jupyter-server/submit-judge-extension/ ./
RUN npm ci --no-audit --no-fund && npm run build:prod

FROM quay.io/jupyter/base-notebook:python-3.12@sha256:8370819f642e83d0ca9c7f26c6e60580a920a69af80607888723b1784f6b1232 AS notebook

USER root
COPY --link --from=ml /payload/ /
# Keep the Jupyter interpreter and expose the shared packages and their CLI scripts.
ENV PYTHONPATH=/usr/local/lib/python3.12/site-packages \
    PYTHONDONTWRITEBYTECODE=1
RUN ln -s /opt/conda/bin/python /usr/local/bin/python

COPY --from=requirements /tmp/notebook.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --no-compile --timeout 600 --retries 10 --prefer-binary \
      --require-hashes --requirement /tmp/requirements.txt && \
    python -m pip check && \
    fix-permissions "${CONDA_DIR}"

COPY pyproject.toml README.md LICENSE /tmp/nitro-contestant-runtime/
RUN pip install --no-cache-dir --no-compile --no-deps --no-build-isolation \
      /tmp/nitro-contestant-runtime && \
    fix-permissions "${CONDA_DIR}"

ARG VCS_REF=unknown
ARG RUNTIME_VERSION=unknown
LABEL org.opencontainers.image.source="https://github.com/MihneaTeodorStoica/contestant-jupyter-server" \
      org.opencontainers.image.version="${RUNTIME_VERSION}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.licenses="AGPL-3.0-only"

COPY --from=extension /tmp/submit-judge-extension/submit_judge_extension/labextension/ /opt/conda/share/jupyter/labextensions/submit-judge-extension/
RUN fix-permissions /opt/conda/share/jupyter/labextensions/submit-judge-extension

COPY jupyter-server/oauth_authenticator.py /etc/jupyter/
COPY jupyter-server/task_files_handler.py /etc/jupyter/
COPY jupyter-server/jupyter_server_config.py /etc/jupyter/
COPY jupyter-server/templates/ /opt/conda/share/jupyter/server/templates/

RUN chmod 644 /etc/jupyter/oauth_authenticator.py && \
    chmod 644 /etc/jupyter/task_files_handler.py && \
    chmod 644 /etc/jupyter/jupyter_server_config.py && \
    chmod -R 755 /opt/conda/share/jupyter/server/templates/ && \
    find /opt/conda/share/jupyter/server/templates/ -type f -exec chmod 644 {} \;

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
      dnsutils \
      libgomp1 \
      iproute2 \
      iptables \
      iputils-ping \
      unzip && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

COPY jupyter-server/network-isolation.sh /usr/local/bin/network-isolation.sh
COPY jupyter-server/start-jupyter.sh /usr/local/bin/start-jupyter.sh

RUN chmod 700 /usr/local/bin/network-isolation.sh \
              /usr/local/bin/start-jupyter.sh && \
    chown root:root /usr/local/bin/network-isolation.sh \
                    /usr/local/bin/start-jupyter.sh

ENV NITRO_SUBMISSION_PROXY_URL=http://submission-proxy:9000 \
    NLTK_DATA=/opt/conda/nltk_data \
    TORCH_HOME=/opt/conda/torch \
    HF_HOME=/opt/conda/huggingface

COPY jupyter-server/prerun/ /tmp/prerun/
WORKDIR /home/${NB_USER}
RUN find /tmp/prerun -maxdepth 1 -name '*.py' -print0 | xargs -0 -r -n1 python && \
    rm -rf /tmp/prerun && \
    mkdir -p /home/${NB_USER}/.cache && \
    chown -R ${NB_UID}:${NB_GID} /home/${NB_USER}/.cache

WORKDIR /home/${NB_USER}

HEALTHCHECK NONE
ENTRYPOINT ["/usr/local/bin/start-jupyter.sh"]
