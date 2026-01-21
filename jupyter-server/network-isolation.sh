#!/bin/bash
# set -e

# echo "=== Configuring Network Isolation ==="

# # Read proxy URL from environment
# PROXY_URL="${PROXY_URL:-}"

# if [ -z "$PROXY_URL" ]; then
#     echo "ERROR: PROXY_URL environment variable not set"
#     exit 1
# fi

# echo "Proxy URL: $PROXY_URL"

# # Parse hostname and port from URL
# # Supports: http://host:port, https://host:port, host:port
# PROXY_HOST=$(echo "$PROXY_URL" | sed -E 's|^https?://||' | cut -d: -f1)
# PROXY_PORT=$(echo "$PROXY_URL" | sed -E 's|^https?://||' | cut -d: -f2 | cut -d/ -f1)

# # Default to port 9000 if not specified
# PROXY_PORT="${PROXY_PORT:-9000}"

# echo "Proxy host: $PROXY_HOST"
# echo "Proxy port: $PROXY_PORT"

# # Resolve hostname to IP if needed
# if [[ ! "$PROXY_HOST" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
#     echo "Resolving hostname: $PROXY_HOST"
#     PROXY_IP=$(getent hosts "$PROXY_HOST" | awk '{ print $1 }' | head -n1)

#     if [ -z "$PROXY_IP" ]; then
#         echo "ERROR: Could not resolve $PROXY_HOST"
#         exit 1
#     fi

#     echo "Resolved to IP: $PROXY_IP"
# else
#     PROXY_IP="$PROXY_HOST"
#     echo "Using IP: $PROXY_IP"
# fi

# # Configure iptables rules
# echo "Configuring iptables..."

# # Flush existing OUTPUT rules (clean slate)
# iptables -F OUTPUT || true

# # Default policy: DROP all outbound traffic
# iptables -P OUTPUT DROP

# # Allow loopback (required for Jupyter internal communication)
# iptables -A OUTPUT -o lo -j ACCEPT

# # Allow DNS queries (needed for initial proxy hostname resolution)
# # Note: This rule can be removed after initial setup if using IP
# iptables -A OUTPUT -p udp --dport 53 -j ACCEPT
# iptables -A OUTPUT -p tcp --dport 53 -j ACCEPT

# # Allow connections to the proxy server ONLY
# iptables -A OUTPUT -p tcp -d "$PROXY_IP" --dport "$PROXY_PORT" -j ACCEPT

# # Allow ESTABLISHED and RELATED connections (return traffic)
# iptables -A OUTPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT

# # Log blocked packets for monitoring (optional, can be disabled for performance)
# # Limit logging to prevent log flooding
# iptables -A OUTPUT -m limit --limit 5/min -j LOG --log-prefix "[NETBLOCK] " --log-level 4

# # Final DROP (implicit, but explicit for clarity)
# iptables -A OUTPUT -j DROP

# echo "=== Network isolation configured successfully ==="
# echo "    Loopback allowed"
# echo "    DNS queries allowed"
# echo "    Proxy access allowed: $PROXY_IP:$PROXY_PORT"
# echo "    All other traffic BLOCKED"
# echo ""

# # Display current rules
# echo "Current iptables rules:"
# iptables -L OUTPUT -n -v --line-numbers

exit 0
