import os
import sys

# Add config directory to path for importing authenticator
sys.path.insert(0, '/etc/jupyter')

# Import the custom identity provider
from oauth_authenticator import OAuthIdentityProvider

# Set the identity provider class
c.ServerApp.identity_provider_class = OAuthIdentityProvider

# Disable token authentication (we're using OAuth instead)
c.ServerApp.token = ''
c.ServerApp.password = ''

# Configure OAuth base URL from environment variable (OAuth requests go through proxy)
c.OAuthIdentityProvider.oauth_base_url = os.environ.get('PROXY_URL', '')

# The submission proxy calls Jupyter under another Host, which the default host-based cookie name would not match
c.OAuthIdentityProvider.cookie_name = 'jupyter_login'

# workaround: Jupyter gets plain HTTP from Traefik, which ends TLS, so it would never add Secure by itself
c.OAuthIdentityProvider.secure_cookie = True

# Optional: Configure token expiry buffer (default: 60 seconds)
c.OAuthIdentityProvider.token_expiry_buffer_seconds = int(
    os.environ.get('OAUTH_TOKEN_EXPIRY_BUFFER', '60')
)

# Security settings
c.ServerApp.allow_origin = '*'  # Configure based on your needs
c.ServerApp.disable_check_xsrf = False
c.ServerApp.open_browser = False
c.ServerApp.ip = '0.0.0.0'
c.ServerApp.port = 8888

# Cookie secret for encrypting cookies (should be set via environment)
# If not set, Jupyter will generate one automatically
if os.environ.get('JUPYTERHUB_COOKIE_SECRET'):
    c.ServerApp.cookie_secret = os.environ['JUPYTERHUB_COOKIE_SECRET'].encode()
