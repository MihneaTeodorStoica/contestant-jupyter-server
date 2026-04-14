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

# Remove startup scripts from filesystem (already loaded in memory, safe to delete)
rm -f /usr/local/bin/network-isolation.sh
rm -f /usr/local/bin/start-jupyter.sh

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
