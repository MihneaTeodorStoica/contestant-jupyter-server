#!/bin/bash
set -e

echo "Starting Jupyter Server with Network Isolation..."

# Apply network isolation (runs as root)
/usr/local/bin/network-isolation.sh

# Verify isolation is active
if ! iptables -L OUTPUT -n | grep -q "policy DROP"; then
    echo "ERROR: Network isolation failed to apply"
    exit 1
fi

echo "Network isolation active. Starting Jupyter..."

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
    --ServerApp.base_url='' \
    --ServerApp.disable_check_xsrf=False
