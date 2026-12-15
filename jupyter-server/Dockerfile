FROM quay.io/jupyter/base-notebook:python-3.11@sha256:c4da10f3c70b5f29c8d0ac08a88554918ae6294f57ce61693b781252d634ce92 AS python-builder

USER root

COPY requirements/notebook.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --timeout 600 --retries 10 --prefer-binary \
      --require-hashes --requirement /tmp/requirements.txt && \
    fix-permissions "${CONDA_DIR}"

COPY pyproject.toml README.md LICENSE /tmp/nitro-contestant-runtime/
RUN pip install --no-cache-dir --no-deps --no-build-isolation \
      /tmp/nitro-contestant-runtime && \
    fix-permissions "${CONDA_DIR}"

FROM quay.io/jupyter/base-notebook:python-3.11@sha256:c4da10f3c70b5f29c8d0ac08a88554918ae6294f57ce61693b781252d634ce92

ARG VCS_REF=unknown
LABEL org.opencontainers.image.source="https://github.com/MihneaTeodorStoica/contestant-jupyter-server" \
      org.opencontainers.image.version="1.0.0" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.licenses="AGPL-3.0-only"

USER root

COPY --from=python-builder /opt/conda /opt/conda

RUN jupyter labextension list && \
    jupyter server extension list

COPY jupyter-server/oauth_authenticator.py /etc/jupyter/
COPY jupyter-server/jupyter_server_config.py /etc/jupyter/
COPY jupyter-server/templates/ /opt/conda/share/jupyter/server/templates/

RUN chmod 644 /etc/jupyter/oauth_authenticator.py && \
    chmod 644 /etc/jupyter/jupyter_server_config.py && \
    chmod -R 755 /opt/conda/share/jupyter/server/templates/ && \
    find /opt/conda/share/jupyter/server/templates/ -type f -exec chmod 644 {} \;

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
      dnsutils \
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
