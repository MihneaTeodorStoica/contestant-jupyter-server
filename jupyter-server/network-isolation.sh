#!/bin/bash
set -e

echo "=== Configuring Network Isolation ==="

# Read proxy URL from environment
PROXY_URL="${PROXY_URL:-}"

if [ -z "$PROXY_URL" ]; then
    echo "ERROR: PROXY_URL environment variable not set"
    exit 1
fi

echo "Proxy URL: $PROXY_URL"

# Parse hostname and port from URL
# Supports: http://host:port, https://host:port, host:port
PROXY_HOST=$(echo "$PROXY_URL" | sed -E 's|^https?://||' | cut -d: -f1)
PROXY_PORT=$(echo "$PROXY_URL" | sed -E 's|^https?://||' | cut -d: -f2 | cut -d/ -f1)

# Default to port 9000 if not specified
PROXY_PORT="${PROXY_PORT:-9000}"

echo "Proxy host: $PROXY_HOST"
echo "Proxy port: $PROXY_PORT"

# Resolve hostname to IP if needed
if [[ ! "$PROXY_HOST" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "Resolving hostname: $PROXY_HOST"
    PROXY_IP=$(getent hosts "$PROXY_HOST" | awk '{ print $1 }' | head -n1)

    if [ -z "$PROXY_IP" ]; then
        echo "ERROR: Could not resolve $PROXY_HOST"
        exit 1
    fi

    echo "Resolved to IP: $PROXY_IP"

    # Pin the proxy hostname to its resolved IP in /etc/hosts so later lookups
    # (e.g. nitro-cli using NITRO_API_BASE_URL) are satisfied locally via NSS
    # "files" instead of a live DNS query. This lets us block DNS outright
    # below, closing off DNS tunneling/exfiltration as an escape hatch.
    # Note: /etc/hosts is a bind-mounted file in Docker, so `sed -i` (which
    # renames a temp file over it) fails with "Device or resource busy".
    # Filter into a scratch file, then truncate-and-rewrite in place instead.
    grep -v "[[:space:]]${PROXY_HOST}\$" /etc/hosts > /tmp/hosts.new || true
    printf '%s\t%s\n' "${PROXY_IP}" "${PROXY_HOST}" >> /tmp/hosts.new
    cat /tmp/hosts.new > /etc/hosts
    rm -f /tmp/hosts.new
else
    PROXY_IP="$PROXY_HOST"
    echo "Using IP: $PROXY_IP"
fi

# Configure iptables rules
echo "Configuring iptables..."

# Flush existing OUTPUT rules (clean slate)
iptables -F OUTPUT || true

# Default policy: DROP all outbound traffic
iptables -P OUTPUT DROP

# DNS queries are intentionally NOT allowed here. Allowing outbound DNS
# (as this script used to) lets contestants resolve/query arbitrary
# nameservers, which is a well-known exfiltration/tunneling vector even
# with all other ports blocked. The proxy hostname is pinned in /etc/hosts
# above instead, so nothing in this container needs to make a DNS query.
#   iptables -A OUTPUT -p udp --dport 53 -j ACCEPT
#   iptables -A OUTPUT -p tcp --dport 53 -j ACCEPT
#
# These DROPs must come BEFORE the loopback ACCEPT below: Docker's embedded
# DNS resolver listens on 127.0.0.11:53, reached via lo, and forwards
# arbitrary queries out through the host. A blanket loopback allow would
# leave that reachable as an open DNS relay, undoing the block above.
#
# Blocking by --dport 53 alone is NOT enough for the 127.0.0.11 case: Docker
# installs a `nat` table OUTPUT rule that DNATs 127.0.0.11:53 to an
# ephemeral port (e.g. 127.0.0.11:54321), and `nat OUTPUT` runs before this
# `filter OUTPUT` chain in the netfilter hook order -- so by the time our
# rules see the packet, the port no longer matches. The destination IP is
# left unchanged by that DNAT, so block on IP instead.
iptables -A OUTPUT -d 127.0.0.11 -j DROP
iptables -A OUTPUT -p udp --dport 53 -j DROP
iptables -A OUTPUT -p tcp --dport 53 -j DROP

# Allow loopback (required for Jupyter internal communication)
iptables -A OUTPUT -o lo -j ACCEPT

# Allow connections to the proxy server ONLY
iptables -A OUTPUT -p tcp -d "$PROXY_IP" --dport "$PROXY_PORT" -j ACCEPT

# Allow ESTABLISHED and RELATED connections (return traffic)
iptables -A OUTPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT

# Log blocked packets for monitoring (optional, can be disabled for performance)
# Limit logging to prevent log flooding
iptables -A OUTPUT -m limit --limit 5/min -j LOG --log-prefix "[NETBLOCK] " --log-level 4

# Final DROP (implicit, but explicit for clarity)
iptables -A OUTPUT -j DROP

echo "=== Network isolation configured successfully ==="
echo "    Loopback allowed"
echo "    DNS queries BLOCKED (proxy hostname pinned in /etc/hosts)"
echo "    Proxy access allowed: $PROXY_IP:$PROXY_PORT"
echo "    All other traffic BLOCKED"
echo ""

# Display current rules
echo "Current iptables rules:"
iptables -L OUTPUT -n -v --line-numbers

exit 0
