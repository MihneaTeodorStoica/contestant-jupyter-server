# ============================================================================
# Stage 1: Build the TypeScript extension
# ============================================================================
FROM quay.io/jupyter/base-notebook:python-3.11 AS ts-builder

USER root

# Install curl and Node.js 20.x LTS (build-time only)
RUN apt-get -y update && apt-get -y upgrade && apt-get -y install curl && \
  curl -fsSL https://deb.nodesource.com/setup_20.x | bash - && \
  apt-get install -y nodejs && \
  apt-get clean && rm -rf /var/lib/apt/lists/*

# Copy and build TypeScript extension
COPY submit-judge-extension/ /tmp/submit-judge-extension/
WORKDIR /tmp/submit-judge-extension

RUN npm install && \
  npm run build:prod

# Prepare built extension for copying
RUN mkdir -p /build-output/labextensions/submit-judge-extension && \
  cp -r submit_judge_extension/labextension/* /build-output/labextensions/submit-judge-extension/

# ============================================================================
# Stage 2: Build and test Python dependencies
# ============================================================================
FROM quay.io/jupyter/base-notebook:python-3.11 AS python-builder

USER root

# Install Python build dependencies
RUN apt-get -y update && apt-get -y upgrade && apt-get -y install \
  build-essential pkg-config cmake ninja-build python3-dev \
  gfortran libopenblas-dev liblapack-dev \
  zlib1g-dev libpng-dev libjpeg-dev libtiff-dev libwebp-dev \
  libxml2-dev libxslt1-dev \
  libffi-dev libssl-dev \
  libsqlite3-dev libbz2-dev liblzma-dev \
  graphviz \
  libnccl2 libnccl-dev && \
  apt-get clean && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --requirement /tmp/requirements.txt && \
  fix-permissions "${CONDA_DIR}"

# ============================================================================
# Stage 3: Cython-compile platform Python files to .so (obfuscation)
# ============================================================================
FROM python-builder AS cython-builder

COPY oauth_authenticator.py /tmp/cython-src/

RUN pip install --no-cache-dir cython && \
    cd /tmp/cython-src && \
    cythonize -i oauth_authenticator.py && \
    rm -f *.py *.c

# ============================================================================
# Stage 4: Runtime image (only installed dependencies)
# ============================================================================
FROM quay.io/jupyter/base-notebook:python-3.11

USER root

# Copy installed Python packages from python-builder stage
COPY --from=python-builder /opt/conda /opt/conda

# Copy ONLY the built extension from ts-builder stage
COPY --from=ts-builder /build-output/labextensions/submit-judge-extension /opt/conda/share/jupyter/labextensions/submit-judge-extension

# Remove source maps and type declarations from extension, then fix permissions
RUN find /opt/conda/share/jupyter/labextensions/submit-judge-extension -name "*.map" -delete && \
    find /opt/conda/share/jupyter/labextensions/submit-judge-extension -name "*.d.ts" -delete && \
    fix-permissions /opt/conda/share/jupyter/labextensions/submit-judge-extension

# Verify extension is discovered by JupyterLab
RUN jupyter labextension list

# Copy Cython-compiled platform code (.so only, no Python source)
COPY --from=cython-builder /tmp/cython-src/*.so /etc/jupyter/
# jupyter_server_config.py uses Jupyter's magic `c` global, which Cython can't compile
COPY jupyter_server_config.py /etc/jupyter/
COPY templates/ /opt/conda/share/jupyter/server/templates/

# Fix permissions on templates and make config world-readable
# (jovyan needs to read jupyter_server_config.py after runuser drops privileges)
RUN chmod 644 /etc/jupyter/jupyter_server_config.py && \
    chmod -R 755 /opt/conda/share/jupyter/server/templates/ && \
    find /opt/conda/share/jupyter/server/templates/ -type f -exec chmod 644 {} \;

# ============================================================================
# Stage 5: Network Isolation Setup
# ============================================================================

# Switch to root to install iptables and configure network isolation
USER root

# Install iptables and networking tools
RUN apt-get update && \
    apt-get install -y \
        iptables \
        iproute2 \
        iputils-ping \
        unzip \
        dnsutils && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

# Copy network isolation scripts
COPY network-isolation.sh /usr/local/bin/network-isolation.sh
COPY start-jupyter.sh /usr/local/bin/start-jupyter.sh

# Make scripts executable by root only
RUN chmod 700 /usr/local/bin/network-isolation.sh && \
    chmod 700 /usr/local/bin/start-jupyter.sh && \
    chown root:root /usr/local/bin/network-isolation.sh && \
    chown root:root /usr/local/bin/start-jupyter.sh

# Container starts as root to configure iptables
# The start-jupyter.sh script will drop to NB_UID after network setup
USER root

# Cache dirs under /opt/conda so root (build) and jovyan (runtime) both resolve the same paths
ENV NLTK_DATA=/opt/conda/nltk_data \
    TORCH_HOME=/opt/conda/torch \
    HF_HOME=/opt/conda/huggingface

# Run prerun scripts from /home/jovyan so relative-path downloads (glove6B/, fasttext/) land
# where contestant code expects them
COPY prerun/ /tmp/prerun/
WORKDIR /home/${NB_USER}
RUN find /tmp/prerun -maxdepth 1 -name '*.py' -print0 | xargs -0 -r -n1 python && \
    rm -rf /tmp/prerun && \
    mkdir -p /home/${NB_USER}/.cache && \
    chown -R ${NB_UID}:${NB_GID} /home/${NB_USER}/.cache

WORKDIR /home/${NB_USER}

# Override the base image's ENTRYPOINT to run our script directly as root
ENTRYPOINT ["/usr/local/bin/start-jupyter.sh"]

# # No CMD needed since ENTRYPOINT is executable
# CMD []
