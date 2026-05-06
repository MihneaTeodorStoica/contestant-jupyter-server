# Pin Python 3.11 to match the jupyter-server container. Cross-version
# cloudpickle loads of contestant code (especially classes defined in
# notebooks) silently hang on first call when Python majors differ.
FROM python:3.11-slim

WORKDIR /app

# Build nsjail from source. Anaconda's miniconda3 image ships a Debian base
# that doesn't package nsjail, so we compile the pinned tag and leave the
# build deps in place — keeps the Dockerfile linear and easy to debug.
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
 && git clone --depth 1 --branch "${NSJAIL_VERSION}" https://github.com/google/nsjail.git /tmp/nsjail \
 && make -C /tmp/nsjail -j"$(nproc)" \
 && install -m 0755 /tmp/nsjail/nsjail /usr/local/bin/nsjail \
 && rm -rf /tmp/nsjail \
 && rm -rf /var/lib/apt/lists/* \
 && nsjail --help >/dev/null

COPY requirements_system.txt .
COPY requirements_contestant.txt .
RUN pip install --no-cache-dir --timeout 600 --retries 10 --prefer-binary \
    -r requirements_system.txt -r requirements_contestant.txt

COPY *.py ./

# Cache root for task files (test_data, train_data, prejudging script).
RUN mkdir -p /var/cache/proxy
ENV PROXY_CACHE_ROOT=/var/cache/proxy

EXPOSE 9000

CMD ["python", "proxy_server.py"]
