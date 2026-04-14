# ============================================================================
# Stage 1: Build dependencies and Cython-compile platform code
# ============================================================================
FROM continuumio/miniconda3:24.1.2-0 AS builder

WORKDIR /build

RUN apt-get update && apt-get install -y build-essential python3-dev && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && \
    pip install --no-cache-dir cython

COPY proxy_server.py .
COPY no_op.py .

RUN cythonize -i proxy_server.py && \
    cythonize -i no_op.py && \
    rm -f *.py *.c

# ============================================================================
# Stage 2: Runtime image (compiled .so only, no Python source)
# ============================================================================
FROM continuumio/miniconda3:24.1.2-0

WORKDIR /app

# Copy installed packages from builder (excludes cython/build tools)
COPY --from=builder /opt/conda /opt/conda

# Copy compiled .so files only
COPY --from=builder /build/*.so .

EXPOSE 9000

CMD ["python", "-c", "import proxy_server; proxy_server.main()"]
