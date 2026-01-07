"""
Custom OAuth IdentityProvider for Jupyter Server 2.0+

This identity provider integrates with an OAuth service that provides
username/password authentication and returns access and refresh tokens.
Token expiration is decoded from the JWT.

Configuration:
    Set these via environment variables:
    - JUDGE_BASE_URL: Base URL for OAuth service
    Authentication is at /auth/login
    Refresh is at /auth/refreshToken
    Profile is at /profile/:username
"""

import json
import time
import base64
import hashlib
from urllib.parse import urlencode

from tornado import web
from tornado.httpclient import AsyncHTTPClient, HTTPRequest, HTTPError
from jupyter_server.auth.identity import IdentityProvider, User
from jupyter_server.base.handlers import JupyterHandler
from traitlets import Unicode, Integer


def hash_password(password):
    """Hash password with SHA-256 and encode as base64 (matching frontend behavior)"""
    password_bytes = password.encode('utf-8')
    password_hash = hashlib.sha256(password_bytes).digest()
    return base64.b64encode(password_hash).decode('utf-8')


class OAuthLoginHandler(JupyterHandler):
    """Handler for /login that displays custom login page and processes credentials"""

    def check_xsrf_cookie(self):
        """Disable XSRF check for login endpoint"""
        pass

    def get(self):
        """Display the login page"""
        # Simple login form - you can customize this
        self.write('''
<!DOCTYPE html>
<html>
<head>
    <title>Jupyter Server Login</title>
    <style>
        body { font-family: sans-serif; display: flex; justify-content: center; align-items: center; height: 100vh; margin: 0; background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); }
        .container { background: white; padding: 40px; border-radius: 12px; box-shadow: 0 20px 60px rgba(0,0,0,0.3); width: 100%; max-width: 400px; }
        h1 { text-align: center; color: #333; margin-bottom: 30px; }
        .form-group { margin-bottom: 20px; }
        label { display: block; color: #333; font-size: 14px; margin-bottom: 8px; }
        input { width: 100%; padding: 12px; border: 2px solid #e0e0e0; border-radius: 8px; font-size: 15px; box-sizing: border-box; }
        input:focus { outline: none; border-color: #667eea; }
        button { width: 100%; padding: 14px; background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); color: white; border: none; border-radius: 8px; font-size: 16px; cursor: pointer; }
        button:hover { opacity: 0.9; }
        .error { background: #fee; color: #c33; padding: 12px; border-radius: 8px; margin-bottom: 20px; display: none; }
    </style>
</head>
<body>
    <div class="container">
        <h1>Jupyter Server</h1>
        <div class="error" id="error"></div>
        <form method="post" id="login-form">
            <div class="form-group">
                <label>Username</label>
                <input type="text" name="username" required autofocus>
            </div>
            <div class="form-group">
                <label>Password</label>
                <input type="password" name="password" required>
            </div>
            <button type="submit">Sign In</button>
        </form>
    </div>
    <script>
        document.getElementById('login-form').addEventListener('submit', async (e) => {
            e.preventDefault();
            const form = e.target;
            const error = document.getElementById('error');
            error.style.display = 'none';
            try {
                const resp = await fetch('/login', {
                    method: 'POST',
                    body: new URLSearchParams(new FormData(form))
                });
                if (resp.redirected) {
                    window.location.href = resp.url;
                } else if (!resp.ok) {
                    const data = await resp.json();
                    error.textContent = data.error || 'Login failed';
                    error.style.display = 'block';
                } else {
                    window.location.href = '/';
                }
            } catch (err) {
                error.textContent = 'Network error';
                error.style.display = 'block';
            }
        });
    </script>
</body>
</html>
        ''')

    async def post(self):
        """Process login credentials and authenticate with OAuth service"""
        username = self.get_argument('username', '')
        password = self.get_argument('password', '')

        if not username or not password:
            self.set_status(400)
            self.finish({'error': 'Username and password are required'})
            return

        identity_provider = self.settings.get('identity_provider')
        if not identity_provider:
            self.set_status(500)
            self.finish({'error': 'Identity provider not configured'})
            return

        try:
            # Hash password with SHA-256 and base64 encode (matching frontend behavior)
            hashed_password = hash_password(password)

            # Authenticate with OAuth service
            result = await identity_provider.authenticate_with_oauth(username, hashed_password)

            if isinstance(result, dict) and 'error' in result:
                # OAuth service returned an error
                self.set_status(401)
                self.finish({'error': result['error']})
            elif result:
                # Store tokens securely in encrypted cookie
                cookie_max_age_days = identity_provider.get_cookie_max_age_days(result.get('exp'))

                self.set_secure_cookie(
                    'oauth_tokens',
                    json.dumps(result),
                    expires_days=cookie_max_age_days,
                    httponly=True,
                    secure=False,
                    samesite='Lax'
                )

                # Redirect to the next page or home
                next_url = self.get_argument('next', '/')
                self.redirect(next_url)
            else:
                self.set_status(401)
                self.finish({'error': 'Invalid credentials'})

        except Exception as e:
            self.log.error(f"Authentication error: {e}")
            self.set_status(500)
            self.finish({'error': str(e)})


class OAuthLogoutHandler(JupyterHandler):
    """Handler for /logout that revokes tokens and clears session"""

    async def get(self):
        """Handle logout - revoke token and clear cookies"""
        # Get tokens from cookie
        tokens_cookie = self.get_secure_cookie('oauth_tokens')

        if tokens_cookie:
            try:
                tokens = json.loads(tokens_cookie.decode('utf-8'))
                refresh_token = tokens.get('refresh_token')

                if refresh_token:
                    identity_provider = self.settings.get('identity_provider')
                    if identity_provider:
                        # Revoke the refresh token
                        await identity_provider.revoke_token(refresh_token)
            except Exception as e:
                self.log.error(f"Error during logout token revocation: {e}")

        # Clear the oauth tokens cookie
        self.clear_cookie('oauth_tokens')

        # Redirect to login page
        self.redirect('/login')


class JudgeConfigHandler(JupyterHandler):
    """Handler to provide judge configuration and access token to frontend"""

    def check_xsrf_cookie(self):
        """Disable XSRF check for config endpoint"""
        pass

    def set_default_headers(self):
        """Set CORS headers for cross-origin requests"""
        self.set_header('Access-Control-Allow-Origin', '*')
        self.set_header('Access-Control-Allow-Methods', 'GET, OPTIONS')
        self.set_header('Access-Control-Allow-Headers', 'Content-Type, Authorization')

    def options(self):
        """Handle preflight OPTIONS request"""
        self.set_status(204)
        self.finish()

    def get(self):
        """Return minimal judge configuration including access token"""
        import os

        # Get tokens from cookie
        tokens_cookie = self.get_secure_cookie('oauth_tokens')
        access_token = ''

        if tokens_cookie:
            try:
                tokens = json.loads(tokens_cookie.decode('utf-8'))
                access_token = tokens.get('access_token', '')
            except Exception as e:
                self.log.error(f"Error reading tokens: {e}")

        # Build minimal configuration response
        # Use PROXY_URL_CLIENT for browser requests, fallback to PROXY_URL
        proxy_url_client = os.environ.get('PROXY_URL_CLIENT', os.environ.get('PROXY_URL', ''))
        config = {
            'proxyUrl': proxy_url_client,
            'accessToken': access_token
        }

        self.set_header('Content-Type', 'application/json')
        self.finish(json.dumps(config))


class OAuthIdentityProvider(IdentityProvider):
    """
    Custom identity provider that validates users against an OAuth service.
    Handles automatic token refresh based on JWT exp claim.
    """

    oauth_base_url = Unicode(
        config=True,
        help="Base URL of the OAuth service (e.g., https://your-service.com)"
    )

    token_expiry_buffer_seconds = Integer(
        60,
        config=True,
        help="Number of seconds before token expiry to trigger refresh"
    )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.http_client = AsyncHTTPClient()

    def decode_jwt_payload(self, token):
        """
        Decode JWT payload without verification to extract claims like 'exp'.
        """
        try:
            parts = token.split('.')
            if len(parts) != 3:
                return None

            payload = parts[1]
            padding = 4 - len(payload) % 4
            if padding != 4:
                payload += '=' * padding

            decoded = base64.urlsafe_b64decode(payload)
            return json.loads(decoded.decode('utf-8'))
        except Exception as e:
            self.log.error(f"Failed to decode JWT: {e}")
            return None

    def get_cookie_max_age_days(self, exp_timestamp):
        """Calculate cookie max age in days based on token expiration"""
        if not exp_timestamp:
            return 7

        current_time = int(time.time())
        seconds_until_expiry = exp_timestamp - current_time

        if seconds_until_expiry <= 0:
            return 0.01

        days = seconds_until_expiry / 86400.0
        return max(days, 0.01)

    def is_token_expired(self, exp_timestamp):
        """Check if a token is expired or about to expire"""
        if not exp_timestamp:
            return True

        current_time = int(time.time())
        return (exp_timestamp - current_time) <= self.token_expiry_buffer_seconds

    async def authenticate_with_oauth(self, username, password):
        """
        Authenticate user with the OAuth service using username and password.
        """
        login_url = f"{self.oauth_base_url.rstrip('/')}/auth/login"
        body = {
            'username': username,
            'password': password,
        }

        try:
            request = HTTPRequest(
                url=login_url,
                method='POST',
                headers={
                    'Content-Type': 'application/x-www-form-urlencoded',
                    'User-Agent': 'JupyterServer/2.0'
                },
                body=urlencode(body),
                validate_cert=False  # Set to True in production with valid certs
            )

            response = await self.http_client.fetch(request)
            tokens = json.loads(response.body.decode('utf-8'))

            # Extract username from x-set-username header
            response_username = response.headers.get('x-set-username', username)

            # Normalize token field names
            access_token = tokens.get('access_token') or tokens.get('accessToken')
            refresh_token = tokens.get('refresh_token') or tokens.get('refreshToken')

            # Decode exp from JWT access token
            jwt_payload = self.decode_jwt_payload(access_token) if access_token else None
            exp = jwt_payload.get('exp') if jwt_payload else None

            return {
                'access_token': access_token,
                'refresh_token': refresh_token,
                'exp': exp,
                'username': response_username
            }

        except HTTPError as e:
            error_msg = f"HTTP {e.code}"
            if e.response and e.response.body:
                try:
                    error_body = json.loads(e.response.body.decode('utf-8'))
                    error_msg = error_body.get('message') or error_body.get('error') or error_msg
                except:
                    pass
            self.log.error(f"OAuth authentication failed for {username}: {e.code} - {error_msg}")
            return {'error': f'Request failed: {error_msg}'}
        except Exception as e:
            self.log.error(f"Unexpected error during authentication: {e}")
            return {'error': f'Request failed: {str(e)}'}

    async def refresh_access_token(self, refresh_token, username):
        """Refresh the access token using the refresh token."""
        refresh_url = f"{self.oauth_base_url.rstrip('/')}/auth/refreshToken"
        body = {'refreshToken': refresh_token}

        try:
            request = HTTPRequest(
                url=refresh_url,
                method='POST',
                headers={
                    'Content-Type': 'application/x-www-form-urlencoded',
                    'User-Agent': 'JupyterServer/2.0'
                },
                body=urlencode(body),
                validate_cert=False  # Set to True in production with valid certs
            )

            response = await self.http_client.fetch(request)
            tokens = json.loads(response.body.decode('utf-8'))

            access_token = tokens.get('access_token') or tokens.get('accessToken')
            new_refresh_token = tokens.get('refresh_token') or tokens.get('refreshToken', refresh_token)

            jwt_payload = self.decode_jwt_payload(access_token) if access_token else None
            exp = jwt_payload.get('exp') if jwt_payload else None

            return {
                'access_token': access_token,
                'refresh_token': new_refresh_token,
                'exp': exp,
                'username': username
            }

        except HTTPError as e:
            self.log.error(f"Token refresh failed: {e}")
            return None
        except Exception as e:
            self.log.error(f"Unexpected error during token refresh: {e}")
            return None

    async def revoke_token(self, refresh_token):
        """Revoke the refresh token with the OAuth service."""
        revoke_url = f"{self.oauth_base_url.rstrip('/')}/auth/revokeToken"
        body = {'refreshToken': refresh_token}

        try:
            request = HTTPRequest(
                url=revoke_url,
                method='POST',
                headers={
                    'Content-Type': 'application/x-www-form-urlencoded',
                    'User-Agent': 'JupyterServer/2.0'
                },
                body=urlencode(body),
                validate_cert=False  # Set to True in production with valid certs
            )

            await self.http_client.fetch(request)
            self.log.info("Token revoked successfully")
            return True

        except HTTPError as e:
            self.log.error(f"Token revocation failed: {e}")
            return False
        except Exception as e:
            self.log.error(f"Unexpected error during token revocation: {e}")
            return False

    async def get_user(self, handler):
        """
        Get the authenticated user from the request.
        This is called by Jupyter Server on every request.
        """
        # Check for OAuth tokens cookie
        tokens_cookie = handler.get_secure_cookie('oauth_tokens')

        if not tokens_cookie:
            return None

        try:
            tokens = json.loads(tokens_cookie.decode('utf-8'))
            username = tokens.get('username')
            access_token = tokens.get('access_token')
            refresh_token = tokens.get('refresh_token')
            exp = tokens.get('exp')

            if not username or not access_token:
                return None

            # Check if token is expired
            if self.is_token_expired(exp):
                self.log.info(f"Access token expired for user {username}, attempting refresh")

                if refresh_token:
                    new_tokens = await self.refresh_access_token(refresh_token, username)

                    if new_tokens:
                        # Update stored tokens
                        cookie_max_age_days = self.get_cookie_max_age_days(new_tokens.get('exp'))
                        handler.set_secure_cookie(
                            'oauth_tokens',
                            json.dumps(new_tokens),
                            expires_days=cookie_max_age_days,
                            httponly=True,
                            secure=False,
                            samesite='Lax'
                        )
                        self.log.info(f"Token refreshed successfully for user {username}")
                        return User(username=username)
                    else:
                        self.log.warning(f"Token refresh failed for user {username}")
                        return None
                else:
                    self.log.warning(f"Token expired and no refresh token for user {username}")
                    return None

            # Token is still valid
            return User(username=username)

        except Exception as e:
            self.log.error(f"Error getting authenticated user: {e}")
            return None

    def get_handlers(self):
        """Return custom handlers for login, logout, and judge config."""
        return [
            ('/login', OAuthLoginHandler),
            ('/logout', OAuthLogoutHandler),
            ('/judge-config', JudgeConfigHandler),
        ]

    @property
    def login_available(self):
        """Tell Jupyter Server that login is available."""
        return True

    def get_login_url(self):
        """Return the login URL."""
        return '/login'
