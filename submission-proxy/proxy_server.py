"""
Judge Submission Proxy Server

This proxy server forwards all requests to the backend judge API.
Specific paths (/tasks, /submit) are transformed to inject organization
and competition slugs. All other paths are forwarded as-is.

Environment variables:
- JUDGE_BASE_URL: Backend judge API base URL
- ORGANIZATION_SLUG: Organization identifier
- COMPETITION_SLUG: Competition identifier
- PROXY_PORT: Port to run proxy server on (default: 9000)
"""

import os
from tornado import web, ioloop, httpclient


class ProxyHandler(web.RequestHandler):
    """Base handler with fully permissive CORS support"""

    def set_default_headers(self):
        """Set fully permissive CORS headers"""
        self.set_header('Access-Control-Allow-Origin', '*')
        self.set_header('Access-Control-Allow-Methods', '*')
        self.set_header('Access-Control-Allow-Headers', '*')
        self.set_header('Access-Control-Expose-Headers', '*')
        self.set_header('Access-Control-Allow-Credentials', 'true')
        self.set_header('Access-Control-Max-Age', '86400')

    async def options(self, path=''):
        """Handle preflight OPTIONS request"""
        self.set_status(204)
        self.finish()


class GenericProxyHandler(ProxyHandler):
    """Generic proxy handler that forwards all requests with optional path transformation"""

    PATH_TRANSFORMS = {
        '/tasks': '/organization/{org}/competition/{comp}/tasks'
    }

    async def _forward_request(self, path=''):
        """Forward request to judge API, applying path transformation if needed"""
        # Get environment configuration
        org_slug = os.environ.get('ORGANIZATION_SLUG', '')
        comp_slug = os.environ.get('COMPETITION_SLUG', '')
        base_url = os.environ.get('JUDGE_BASE_URL', '').rstrip('/')

        # Normalize path
        if not path.startswith('/'):
            path = '/' + path

        # Transform path if needed
        if path in self.PATH_TRANSFORMS:
            # Direct match
            transformed_path = self.PATH_TRANSFORMS[path].format(
                org=org_slug,
                comp=comp_slug
            )
        elif path.startswith('/task/') and '/submit' in path:
            # Handle /task/{taskId}/submit pattern
            # Transform to /organization/{org}/competition/{comp}/task/{taskId}/submit
            transformed_path = f'/organization/{org_slug}/competition/{comp_slug}{path}'
        else:
            transformed_path = path

        # Build target URL
        url = f"{base_url}{transformed_path}"

        # Preserve query string
        if self.request.query:
            url = f"{url}?{self.request.query}"

        # Copy all headers except Host and Content-Length
        headers = {}
        for name, value in self.request.headers.get_all():
            if name.lower() not in ('host', 'content-length'):
                headers[name] = value

        # Forward request
        http_client = httpclient.AsyncHTTPClient()

        try:
            request = httpclient.HTTPRequest(
                url=url,
                method=self.request.method,
                headers=headers,
                body=self.request.body if self.request.body else None,
                validate_cert=False,
                allow_nonstandard_methods=True
            )

            response = await http_client.fetch(request)

            # Forward response headers
            for name, value in response.headers.get_all():
                if name.lower() not in ('transfer-encoding', 'content-encoding'):
                    self.set_header(name, value)

            # Forward response
            self.set_status(response.code)
            self.write(response.body)

        except httpclient.HTTPError as e:
            # Forward error response
            self.set_status(e.code if e.code else 500)
            if e.response:
                for name, value in e.response.headers.get_all():
                    if name.lower() not in ('transfer-encoding', 'content-encoding'):
                        self.set_header(name, value)
                if e.response.body:
                    self.write(e.response.body)
        except Exception as e:
            # Handle unexpected errors
            self.set_status(500)
            self.set_header('Content-Type', 'application/json')
            self.write(f'{{"error": "{str(e)}"}}')

    async def get(self, path=''):
        await self._forward_request(path)

    async def post(self, path=''):
        await self._forward_request(path)

    async def put(self, path=''):
        await self._forward_request(path)

    async def delete(self, path=''):
        await self._forward_request(path)

    async def patch(self, path=''):
        await self._forward_request(path)


class HealthHandler(ProxyHandler):
    """Health check endpoint with CORS support"""

    def get(self):
        self.set_header('Content-Type', 'application/json')
        self.write('{"status": "healthy"}')


def make_app():
    """Create Tornado application"""
    return web.Application([
        (r"/health", HealthHandler),
        (r"/(.*)", GenericProxyHandler),
    ])


if __name__ == "__main__":
    port = int(os.environ.get('PROXY_PORT', 9000))
    judge_url = os.environ.get('JUDGE_BASE_URL', 'not set')
    org_slug = os.environ.get('ORGANIZATION_SLUG', 'not set')
    comp_slug = os.environ.get('COMPETITION_SLUG', 'not set')

    app = make_app()
    app.listen(port)

    print(f"Submission Proxy Server listening on port {port}")
    print(f"Forwarding to: {judge_url}")
    print(f"Organization: {org_slug}")
    print(f"Competition: {comp_slug}")

    ioloop.IOLoop.current().start()
