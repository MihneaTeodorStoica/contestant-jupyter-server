# ============================================================================
# Stage 1: Build the TypeScript extension
# ============================================================================
FROM quay.io/jupyter/base-notebook:python-3.11 AS builder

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
    npm run build

# Prepare built extension for copying
RUN mkdir -p /build-output/labextensions/submit-judge-extension && \
    cp -r submit_judge_extension/labextension/* /build-output/labextensions/submit-judge-extension/

# ============================================================================
# Stage 2: Runtime image (no Node.js/npm)
# ============================================================================
FROM quay.io/jupyter/base-notebook:python-3.11

USER root

# Copy ONLY the built extension from builder stage
COPY --from=builder /build-output/labextensions/submit-judge-extension /opt/conda/share/jupyter/labextensions/submit-judge-extension

# Fix permissions for multi-user Jupyter environment
RUN fix-permissions /opt/conda/share/jupyter/labextensions/submit-judge-extension

# Verify extension is discovered by JupyterLab
RUN jupyter labextension list

# Copy OAuth authenticator and configuration
COPY oauth_authenticator.py /etc/jupyter/
COPY jupyter_server_config.py /etc/jupyter/
COPY templates/ /opt/conda/share/jupyter/server/templates/

# Fix permissions so non-root user can read config files
RUN chmod 644 /etc/jupyter/jupyter_server_config.py /etc/jupyter/oauth_authenticator.py && \
    chmod -R 644 /opt/conda/share/jupyter/server/templates/

WORKDIR /home/${NB_USER}

USER ${NB_UID}
