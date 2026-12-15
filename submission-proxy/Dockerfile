FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ARG VCS_REF=unknown
ARG NSJAIL_VERSION=3.6
LABEL org.opencontainers.image.source="https://github.com/MihneaTeodorStoica/contestant-jupyter-server" \
      org.opencontainers.image.version="1.3.0" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.licenses="AGPL-3.0-only"

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
      autoconf \
      bison \
      ca-certificates \
      flex \
      gcc \
      g++ \
      git \
      libnl-route-3-dev \
      libgomp1 \
      libprotobuf-dev \
      libtool \
      make \
      pkg-config \
      protobuf-compiler \
    && git clone --depth 1 --branch "${NSJAIL_VERSION}" \
      https://github.com/google/nsjail.git /tmp/nsjail \
    && make -C /tmp/nsjail -j"$(nproc)" \
    && install -m 0755 /tmp/nsjail/nsjail /usr/local/bin/nsjail \
    && rm -rf /tmp/nsjail /var/lib/apt/lists/* \
    && nsjail --help >/dev/null

COPY requirements/base.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --timeout 600 --retries 10 --prefer-binary \
      --require-hashes --requirement /tmp/requirements.txt

COPY pyproject.toml README.md LICENSE /tmp/nitro-contestant-runtime/
RUN pip install --no-cache-dir --no-deps --no-build-isolation \
      /tmp/nitro-contestant-runtime

COPY submission-proxy/*.py ./

RUN mkdir -p /var/cache/proxy
ENV PROXY_CACHE_ROOT=/var/cache/proxy

EXPOSE 9000
CMD ["python", "proxy_server.py"]
