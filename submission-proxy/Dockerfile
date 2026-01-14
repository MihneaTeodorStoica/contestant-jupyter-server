FROM continuumio/miniconda3:24.1.2-0

WORKDIR /app

# Copy requirements and install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy proxy server and fallback script
COPY proxy_server.py .
COPY no_op.py .

# Expose proxy port
EXPOSE 9000

# Run proxy server
CMD ["python", "proxy_server.py"]
