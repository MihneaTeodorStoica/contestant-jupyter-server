#!/bin/bash
set -e

# Accept base URL as first argument (default to empty string)
BASE_URL="${1:-}"

echo "Starting Jupyter Server with Network Isolation..."
echo "Base URL: ${BASE_URL}"

# Apply network isolation (runs as root)
/usr/local/bin/network-isolation.sh

# Verify isolation is active
if ! iptables -L OUTPUT -n | grep -q "policy DROP"; then
    echo "ERROR: Network isolation failed to apply"
    exit 1
fi

echo "Network isolation active. Starting Jupyter..."

# nitro-cli in user terminals talks to the submission proxy
export NITRO_API_BASE_URL="${PROXY_URL}"

# Allow unzip to extract very large archives without tripping the zip-bomb heuristic
export UNZIP_DISABLE_ZIPBOMB_DETECTION=TRUE

# Drop to non-root user and start Jupyter
# The exec ensures Jupyter receives signals properly
# Use runuser instead of su - to preserve environment (conda path)
exec runuser -u "${NB_USER}" -- jupyter lab \
    --ip=0.0.0.0 \
    --port=8888 \
    --no-browser \
    --ServerApp.token='' \
    --ServerApp.password='' \
    --ServerApp.allow_origin='*' \
    --ServerApp.base_url="${BASE_URL}" \
    --ServerApp.disable_check_xsrf=False
