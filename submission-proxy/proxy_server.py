"""
Judge Submission Proxy Server

This proxy server:
1. Proxies requests to the backend judge API
2. Handles CORS to allow frontend requests

Environment variables:
- JUDGE_BASE_URL: Backend judge API base URL
- PROXY_PORT: Port to run proxy server on (default: 9000)

S3 configuration (for future use):
- S3_URL: S3 endpoint URL
- S3_BUCKET: S3 bucket name
- S3_ACCESS_KEY_ID: S3 access key ID
- S3_ACCESS_KEY_FILE: Path to file containing S3 access key (loaded via Docker secrets in prod)
- S3_SCRIPT_KEY: S3 object key for script
"""

import os
import json
from tornado import web, ioloop, httpclient


def load_s3_config():
    """Load S3 configuration from environment for future use"""
    config = {
        's3_url': os.environ.get('S3_URL', ''),
        's3_bucket': os.environ.get('S3_BUCKET', ''),
        's3_access_key_id': os.environ.get('S3_ACCESS_KEY_ID', ''),
        's3_script_key': os.environ.get('S3_SCRIPT_KEY', 'presubmit.py')
    }

    # Load access key from file if available
    key_file = os.environ.get('S3_ACCESS_KEY_FILE')
    if key_file and os.path.exists(key_file):
        with open(key_file, 'r') as f:
            config['s3_access_key'] = f.read().strip()
    else:
        config['s3_access_key'] = os.environ.get('S3_ACCESS_KEY', '')

    return config


class ProxyHandler(web.RequestHandler):
    """Base handler with CORS support"""

    def set_default_headers(self):
        """Set CORS headers"""
        self.set_header('Access-Control-Allow-Origin', '*')
        self.set_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.set_header('Access-Control-Allow-Headers', 'Content-Type, Authorization')

    def options(self, *args):
        """Handle preflight OPTIONS request"""
        self.set_status(204)
        self.finish()


class TasksProxyHandler(ProxyHandler):
    """Proxy handler for GET /tasks endpoint"""

    async def get(self):
        """Forward GET request to judge API"""
        # Get authorization header
        auth_header = self.request.headers.get('Authorization', '')

        # Get query parameters
        org_slug = self.get_argument('org')
        comp_slug = self.get_argument('comp')

        # Build target URL
        base_url = os.environ.get('JUDGE_BASE_URL', '')
        url = f"{base_url}/organization/{org_slug}/competition/{comp_slug}/tasks"

        # Forward request
        http_client = httpclient.AsyncHTTPClient()

        try:
            request = httpclient.HTTPRequest(
                url=url,
                method='GET',
                headers={
                    'Authorization': auth_header,
                    'Content-Type': 'application/json'
                },
                validate_cert=False
            )

            response = await http_client.fetch(request)

            # Forward response
            self.set_header('Content-Type', 'application/json')
            self.write(response.body)

        except httpclient.HTTPError as e:
            self.set_status(e.code)
            if e.response and e.response.body:
                self.write(e.response.body)
            else:
                self.write(json.dumps({'error': str(e)}))
        except Exception as e:
            self.set_status(500)
            self.write(json.dumps({'error': str(e)}))


class SubmitProxyHandler(ProxyHandler):
    """Proxy handler for POST /submit endpoint"""

    async def post(self):
        """Forward POST request to judge API"""
        # Get parameters
        auth_header = self.request.headers.get('Authorization', '')
        org_slug = self.get_argument('org')
        comp_slug = self.get_argument('comp')
        task_id = self.get_argument('task')

        # Get multipart form data
        source_code_file = self.request.files.get('sourceCode', [None])[0]
        output_file = self.request.files.get('output', [None])[0]
        note = self.get_argument('note', '')

        if not source_code_file or not output_file:
            self.set_status(400)
            self.write(json.dumps({'error': 'Missing required files'}))
            return

        # Build target URL
        base_url = os.environ.get('JUDGE_BASE_URL', '')
        url = f"{base_url}/organization/{org_slug}/competition/{comp_slug}/task/{task_id}/submit"

        # Prepare multipart form data for forwarding
        boundary = '----ProxyBoundary'
        body_parts = []

        # Add sourceCode file
        body_parts.append(f'--{boundary}\r\n'.encode())
        body_parts.append(f'Content-Disposition: form-data; name="sourceCode"; filename="{source_code_file["filename"]}"\r\n'.encode())
        body_parts.append(b'Content-Type: application/octet-stream\r\n\r\n')
        body_parts.append(source_code_file['body'])
        body_parts.append(b'\r\n')

        # Add output file
        body_parts.append(f'--{boundary}\r\n'.encode())
        body_parts.append(f'Content-Disposition: form-data; name="output"; filename="{output_file["filename"]}"\r\n'.encode())
        body_parts.append(b'Content-Type: application/octet-stream\r\n\r\n')
        body_parts.append(output_file['body'])
        body_parts.append(b'\r\n')

        # Add note
        body_parts.append(f'--{boundary}\r\n'.encode())
        body_parts.append(b'Content-Disposition: form-data; name="note"\r\n\r\n')
        body_parts.append(note.encode())
        body_parts.append(b'\r\n')

        # End boundary
        body_parts.append(f'--{boundary}--\r\n'.encode())

        body = b''.join(body_parts)

        # Forward request
        http_client = httpclient.AsyncHTTPClient()

        try:
            request = httpclient.HTTPRequest(
                url=url,
                method='POST',
                headers={
                    'Authorization': auth_header,
                    'Content-Type': f'multipart/form-data; boundary={boundary}'
                },
                body=body,
                validate_cert=False
            )

            response = await http_client.fetch(request)

            # Forward response
            self.set_header('Content-Type', 'application/json')
            self.write(response.body)

        except httpclient.HTTPError as e:
            self.set_status(e.code)
            if e.response and e.response.body:
                self.write(e.response.body)
            else:
                self.write(json.dumps({'error': str(e)}))
        except Exception as e:
            self.set_status(500)
            self.write(json.dumps({'error': str(e)}))


class HealthHandler(web.RequestHandler):
    """Health check endpoint"""

    def get(self):
        self.write({'status': 'healthy'})


def make_app():
    """Create Tornado application"""
    return web.Application([
        (r"/health", HealthHandler),
        (r"/tasks", TasksProxyHandler),
        (r"/submit", SubmitProxyHandler),
    ])


if __name__ == "__main__":
    # Load S3 config (for future use)
    s3_config = load_s3_config()

    port = int(os.environ.get('PROXY_PORT', 9000))
    app = make_app()
    app.listen(port)
    print(f"Submission Proxy Server listening on port {port}")
    print(f"JUDGE_BASE_URL: {os.environ.get('JUDGE_BASE_URL', 'not set')}")
    print(f"S3 Config loaded (not currently used):")
    print(f"  S3_URL: {s3_config['s3_url'] or 'not set'}")
    print(f"  S3_BUCKET: {s3_config['s3_bucket'] or 'not set'}")
    print(f"  S3_SCRIPT_KEY: {s3_config['s3_script_key']}")
    ioloop.IOLoop.current().start()
