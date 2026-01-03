# Contestant Jupyter Server

A Docker-based Jupyter Server environment with OAuth authentication and pre-installed data science libraries.

## Features

- **OAuth Authentication**: Secure login using your OAuth service (username/password flow)
- **Automatic Token Refresh**: Seamless token renewal based on expiration timestamps
- **Data Science Stack**: Pre-installed ML/AI libraries including PyTorch, TensorFlow, scikit-learn, and more
- **Docker-based**: Easy deployment and consistent environment

## OAuth Authentication

This Jupyter Server uses a custom authenticator that integrates with your OAuth service. Users log in with their username and password, and the server handles token management automatically.

### Required Environment Variables

Set these environment variables when running the container:

| Variable | Description | Example |
|----------|-------------|---------|
| `OAUTH_BASE_URL` | **Required** - Base URL for OAuth service | `https://your-service.com` |
| `OAUTH_TOKEN_EXPIRY_BUFFER` | Optional - Seconds before expiry to trigger refresh (default: 60) | `60` |

### OAuth Service Requirements

Your OAuth service should provide the following endpoints:

1. **Login Endpoint** (`/auth/login`):
   - Accepts: `username`, `password` (via POST form data)
   - Returns: JSON with `accessToken`, `refreshToken` (JWT tokens)
   - Headers: Must include `x-set-username` header with the username

2. **Refresh Endpoint** (`/auth/refreshToken`):
   - Accepts: `refreshToken` (via POST form data)
   - Returns: JSON with `accessToken` (and optionally new `refreshToken`)

3. **Profile Endpoint** (`/profile/:username`):
   - Accepts: `Authorization: Bearer <access_token>` header
   - Returns: User profile data (used for token validation)

### Example OAuth Response Format

Login response (`/auth/login`):

```json
{
  "accessToken": "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9...",
  "refreshToken": "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9..."
}
```

Response headers:
```
x-set-username: john_doe
```

The JWT `accessToken` should contain an `exp` claim (Unix timestamp) which will be decoded automatically.

## Running the Container

### Basic Usage

```bash
docker run -p 8888:8888 \
  -e OAUTH_BASE_URL=https://your-service.com \
  registry.gitlab.com/nitronlp/contestant-jupyter-server:latest
```

### With Optional Configuration

```bash
docker run -p 8888:8888 \
  -e OAUTH_BASE_URL=https://your-service.com \
  -e OAUTH_TOKEN_EXPIRY_BUFFER=120 \
  -v /path/to/notebooks:/home/jovyan/work \
  registry.gitlab.com/nitronlp/contestant-jupyter-server:latest
```

### Docker Compose Example

```yaml
version: '3.8'
services:
  jupyter:
    image: registry.gitlab.com/nitronlp/contestant-jupyter-server:latest
    ports:
      - "8888:8888"
    environment:
      - OAUTH_BASE_URL=https://your-service.com
    volumes:
      - ./notebooks:/home/jovyan/work
```

## How It Works

1. User navigates to `http://localhost:8888`
2. If not authenticated, redirected to `/login` page
3. User enters username and password
4. Jupyter Server calls `OAUTH_BASE_URL/auth/login` with credentials
5. OAuth service returns `accessToken` and `refreshToken` (JWTs) with `x-set-username` header
6. Jupyter decodes the `exp` claim from the JWT access token
7. Tokens are stored in encrypted cookies
8. User is redirected to Jupyter interface
9. On every request, Jupyter checks token expiration (from decoded JWT)
10. If token expires soon, it's automatically refreshed via `/auth/refreshToken`
11. User stays logged in seamlessly

## Is This Approach Secure?

**Yes**, this approach is secure and does NOT require a full OIDC provider:

✅ **Secure token storage**: Tokens stored in encrypted cookies
✅ **Automatic refresh**: Tokens refreshed before expiration
✅ **HTTPS ready**: Works with TLS/SSL in production
✅ **Standard OAuth2**: Uses OAuth2 password grant flow

**When to use full OIDC:**
- You have multiple services needing single sign-on (SSO)
- You need standardized discovery endpoints
- You want third-party integrations

**This custom authenticator is perfect when:**
- You have an existing OAuth service with username/password auth
- You want simple integration without full OIDC complexity
- This is the only service needing authentication (or you'll add SSO later)

## Installed Libraries

The container includes extensive data science libraries:

- **ML Frameworks**: PyTorch (CPU), TensorFlow, Keras
- **ML Tools**: scikit-learn, XGBoost, LightGBM, CatBoost
- **NLP**: spaCy, NLTK, transformers, Gensim
- **Data**: pandas, NumPy, SciPy
- **Visualization**: matplotlib, seaborn, Plotly
- **And many more** - see [requirements.txt](docker/requirements.txt)

## Building the Image

```bash
cd docker
docker build -t contestant-jupyter-server docker
```

## GitLab CI/CD

The project includes a GitLab CI pipeline that automatically:
1. Builds the Docker image on pushes to `main`
2. Tags with commit SHA and `latest`
3. Pushes to GitLab Container Registry

## Troubleshooting

### Users redirected to login repeatedly
- Check that `OAUTH_BASE_URL` is correct and accessible
- Verify your OAuth service is returning JWT tokens with `exp` claim
- Check Jupyter logs for authentication errors
- Ensure `/auth/login` endpoint returns `x-set-username` header

### "Authentication service error"
- Verify `OAUTH_BASE_URL` is accessible from the container
- Check that endpoints exist: `/auth/login`, `/auth/refreshToken`, `/profile/:username`
- Check network connectivity and firewall rules
- Ensure OAuth endpoints are returning proper JSON responses

### Token refresh failing
- Verify `/auth/refreshToken` endpoint accepts `refreshToken` parameter
- Check that refresh tokens are valid JWTs
- Ensure the endpoint returns a new `accessToken`
