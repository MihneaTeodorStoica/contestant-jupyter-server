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

import asyncio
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

from task_files_handler import ExtractHandler, TaskFilesHandler


def hash_password(password):
    """Hash password with SHA-256 and encode as base64 (matching frontend behavior)"""
    password_bytes = password.encode('utf-8')
    password_hash = hashlib.sha256(password_bytes).digest()
    return base64.b64encode(password_hash).decode('utf-8')


class OAuthLoginHandler(JupyterHandler):
    """Handler for /login that displays custom login page and processes credentials"""

    _LEGACY_TOKENS_COOKIE = 'oauth_tokens'

    def check_xsrf_cookie(self):
        """Disable XSRF check for login endpoint"""
        pass

    def get(self):
        """Display the login page"""
        import os

        # Try multiple possible paths for the template
        # When running in Docker, templates are at /opt/conda/share/jupyter/server/templates/
        # When running locally, they're relative to this file
        possible_paths = [
            '/opt/conda/share/jupyter/server/templates/login.html',  # Docker path
            os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates', 'login.html'),  # Local path
        ]

        login_html = None
        for template_path in possible_paths:
            if os.path.exists(template_path):
                try:
                    with open(template_path, 'r', encoding='utf-8') as f:
                        login_html = f.read()
                    self.log.info(f"Login template loaded from {template_path}")
                    break
                except Exception as e:
                    self.log.error(f"Error reading template from {template_path}: {e}")
                    continue

        if login_html:
            # Inject CONTESTANT_USERNAME into the template if available
            contestant_username = os.environ.get('CONTESTANT_USERNAME', '')
            if contestant_username:
                # Replace the username input field to be pre-filled and readonly
                login_html = login_html.replace(
                    'id="username"',
                    f'id="username" value="{contestant_username}" readonly'
                )
                # Also update the autofocus to password field instead
                login_html = login_html.replace(
                    'autofocus',
                    ''
                ).replace(
                    'id="password"',
                    'id="password" autofocus'
                )
            login_html = login_html.replace('__BASE_URL__', self.base_url)
            self.write(login_html)
        else:
            self.log.error(f"Login template not found. Tried: {', '.join(possible_paths)}")
            self.set_status(500)
            self.finish("Login page not available")

    async def post(self):
        """Process login credentials and authenticate with OAuth service"""
        import os

        username = self.get_argument('username', '')
        password = self.get_argument('password', '')

        if not username or not password:
            self.set_status(400)
            self.finish({'error': 'Username and password are required'})
            return

        # Check if username matches CONTESTANT_USERNAME environment variable
        contestant_username = os.environ.get('CONTESTANT_USERNAME')
        if contestant_username and username != contestant_username:
            self.set_status(404)
            self.finish({'error': 'You may only use your own username'})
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
                identity_provider._tokens = result
                user = User(username=result['username'])
                identity_provider.set_login_cookie(self, user)
                self.clear_cookie(self._LEGACY_TOKENS_COOKIE)

                # Redirect to the next page or home
                next_url = self.get_argument('next', self.base_url)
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
        identity_provider = self.settings.get('identity_provider')

        if self.current_user:
            refresh_token = identity_provider._tokens['refresh_token']
            identity_provider._tokens = None
            await identity_provider.revoke_token(refresh_token)

        identity_provider.clear_login_cookie(self)

        # Redirect to login page
        self.redirect(self.base_url + 'login')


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

    async def get(self):
        """Return minimal judge configuration including access token"""
        import os

        access_token = ''
        if self.current_user:
            identity_provider = self.settings.get('identity_provider')
            access_token = identity_provider._tokens['access_token']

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

    _REFRESH_REFUSED_STATUS_CODES = (401, 325)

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
        self._tokens = None
        # Lock to prevent concurrent refresh attempts with token rotation
        self._refresh_lock = asyncio.Lock()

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

            response_username = response.headers.get('x-username')
            if not response_username:
                self.log.error(f"OAuth login response for {username} has no x-username header")
                return {'error': 'Request failed: the judge did not return a username'}

            # Normalize token field names
            access_token = tokens.get('access_token') or tokens.get('accessToken')
            refresh_token = tokens.get('refresh_token') or tokens.get('refreshToken')

            # Decode exp from JWT access token (for checking if access token is expired)
            access_jwt_payload = self.decode_jwt_payload(access_token) if access_token else None
            access_token_exp = access_jwt_payload.get('exp') if access_jwt_payload else None

            return {
                'access_token': access_token,
                'refresh_token': refresh_token,
                'access_token_exp': access_token_exp,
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
        """Refresh the access token using the refresh token.

        Returns None when the judge refuses the refresh token. Raises on any other failure.
        """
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

            # Decode exp from JWT access token (for checking if access token is expired)
            access_jwt_payload = self.decode_jwt_payload(access_token) if access_token else None
            access_token_exp = access_jwt_payload.get('exp') if access_jwt_payload else None

            self.log.info(f"Token refreshed successfully for user {username}")

            return {
                'access_token': access_token,
                'refresh_token': new_refresh_token,
                'access_token_exp': access_token_exp,
                'username': username
            }

        except HTTPError as e:
            if e.code not in self._REFRESH_REFUSED_STATUS_CODES:
                raise
            self.log.error(f"Token refresh refused for user {username}: {e}")
            return None

    async def revoke_token(self, refresh_token):
        """Revoke the refresh token with the OAuth service."""
        revoke_url = f"{self.oauth_base_url.rstrip('/')}/auth/sessions/current"
        body = {'refreshToken': refresh_token}

        try:
            request = HTTPRequest(
                url=revoke_url,
                method='DELETE',
                headers={
                    'Content-Type': 'application/x-www-form-urlencoded',
                    'User-Agent': 'JupyterServer/2.0'
                },
                body=urlencode(body),
                allow_nonstandard_methods=True,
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
        """Get the logged-in user, refreshing the judge tokens shortly before the access token expires."""
        user = self.get_user_cookie(handler)
        if not user:
            return None
        if not self._holds_tokens_for_user(user):
            return None
        if not self.is_token_expired(self._tokens['access_token_exp']):
            return user

        async with self._refresh_lock:
            if not self._holds_tokens_for_user(user):
                return None
            if not self.is_token_expired(self._tokens['access_token_exp']):
                return user

            self.log.info(f"Access token expired for user {user.username}, attempting refresh")
            refresh_token = self._tokens['refresh_token']
            try:
                new_tokens = await self.refresh_access_token(refresh_token, user.username)
            except Exception as e:
                self.log.error(f"Token refresh failed for user {user.username}, keeping the current tokens: {e}")
                return user

            self._tokens = new_tokens
            if not new_tokens:
                return None

        return user

    def _holds_tokens_for_user(self, user):
        return self._tokens is not None and self._tokens['username'] == user.username

    def get_handlers(self):
        """Return custom handlers for login, logout, and judge config."""
        return [
            ('/login', OAuthLoginHandler),
            ('/logout', OAuthLogoutHandler),
            ('/judge-config', JudgeConfigHandler),
            (r'/task-files/(\d+)', TaskFilesHandler),
            ('/extract', ExtractHandler),
        ]

    @property
    def login_available(self):
        """Tell Jupyter Server that login is available."""
        return True

    def get_login_url(self):
        """Return the login URL."""
        return '/login'
