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
import sys
import json
import tempfile
import subprocess
import re as regex
from tornado import web, ioloop, httpclient
import boto3
from botocore.client import Config




def get_s3_secret_key():
    """Read S3 secret key from secrets file"""
    secret_file = os.environ.get('S3_ACCESS_KEY_FILE', '')
    if secret_file and os.path.exists(secret_file):
        with open(secret_file, 'r') as f:
            return f.read().strip()
    return os.environ.get('S3_SECRET_ACCESS_KEY', '')


def get_s3_client():
    """Create and return S3 client configured from environment variables"""
    s3_url = os.environ.get('S3_URL', '').rstrip('/')
    access_key_id = os.environ.get('S3_ACCESS_KEY_ID', '')
    secret_access_key = get_s3_secret_key()

    return boto3.client(
        's3',
        endpoint_url=s3_url,
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_access_key,
        config=Config(signature_version='s3v4'),
        region_name='auto'
    )


def download_script_from_s3(org_slug, comp_slug, task_id):
    """Download the preprocessing script from S3 bucket

    Args:
        org_slug: Organization slug
        comp_slug: Competition slug
        task_id: Task ID from the request path

    Returns:
        Path to the downloaded script file
    """
    bucket = os.environ.get('S3_BUCKET', '')

    if not bucket:
        raise ValueError("S3_BUCKET must be set")

    # Build the script key: org_slug/comp_slug/task_id/pre_judging_script
    script_key = f"{org_slug}/{comp_slug}/{task_id}/pre_judging_script"

    s3_client = get_s3_client()

    # Create a temporary file to store the script
    temp_file = tempfile.NamedTemporaryFile(mode='w', suffix='.py', delete=False)
    temp_path = temp_file.name
    temp_file.close()

    try:
        # Download the script from S3
        s3_client.download_file(bucket, script_key, temp_path)

        # Write the contents to stdout for docker logs
        with open(temp_path, 'r') as f:
            file_contents = f.read()
            sys.stdout.write(f"Downloaded script from S3 (key: {script_key}):\n")
            sys.stdout.write("=" * 80 + "\n")
            sys.stdout.write(file_contents)
            sys.stdout.write("\n" + "=" * 80 + "\n")
            sys.stdout.flush()

        return temp_path
    except Exception as e:
        # Clean up temp file on error
        if os.path.exists(temp_path):
            os.unlink(temp_path)
        raise Exception(f"Failed to download script from S3 (key: {script_key}): {str(e)}")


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

    # Class-level cache for pre-judging scripts: {task_id: script_path}
    _pre_judging_script_cache = {}

    def _rebuild_multipart_body(self, files_dict, arguments_dict, content_type):
        """Rebuild multipart form data body from files and arguments"""
        import re

        # Extract boundary from content-type
        boundary_match = re.search(r'boundary=([^;]+)', content_type)
        if not boundary_match:
            return None

        boundary = boundary_match.group(1).strip('"')
        parts = []

        # Add file fields
        for field_name, file_list in files_dict.items():
            for file_info in file_list:
                part = f'--{boundary}\r\n'.encode()
                part += f'Content-Disposition: form-data; name="{field_name}"; filename="{file_info["filename"]}"\r\n'.encode()
                part += f'Content-Type: {file_info["content_type"]}\r\n\r\n'.encode()
                part += file_info['body']
                part += b'\r\n'
                parts.append(part)

        # Add regular form fields
        for field_name, value_list in arguments_dict.items():
            for value in value_list:
                part = f'--{boundary}\r\n'.encode()
                part += f'Content-Disposition: form-data; name="{field_name}"\r\n\r\n'.encode()
                if isinstance(value, bytes):
                    part += value
                else:
                    part += value.encode('utf-8')
                part += b'\r\n'
                parts.append(part)

        # Add final boundary
        parts.append(f'--{boundary}--\r\n'.encode())

        return b''.join(parts)

    async def _preprocess_submit(self, path, body):
        """
        Preprocess submission data before forwarding to judge.
        Downloads and executes a Python script from S3 to process the submission.
        Scripts are cached after first download.

        Args:
            path: The request path (e.g., '/task/{taskId}/submit')
            body: The request body (bytes)

        Returns:
            Processed body (bytes) to forward to judge
        """
        contestant_output_file = None
        submission_file = None

        try:
            # Extract task ID from path (e.g., '/task/123/submit' -> '123')
            import re
            match = re.search(r'/task/([^/]+)/submit', path)
            if not match:
                sys.stdout.write(f"Could not extract task ID from path: {path}\n")
                sys.stdout.flush()
                return body

            task_id = match.group(1)

            # Check if script is already cached
            if task_id not in self._pre_judging_script_cache:
                # Get organization and competition slugs from environment
                org_slug = os.environ.get('ORGANIZATION_SLUG', '')
                comp_slug = os.environ.get('COMPETITION_SLUG', '')

                if not org_slug or not comp_slug:
                    sys.stdout.write("ORGANIZATION_SLUG and COMPETITION_SLUG must be set\n")
                    sys.stdout.flush()
                    return body

                # Download and cache the preprocessing script from S3
                script_path = download_script_from_s3(org_slug, comp_slug, task_id)
                self._pre_judging_script_cache[task_id] = script_path
                sys.stdout.write(f"Downloaded and cached pre-judging script for task: {task_id}\n")
                sys.stdout.flush()
            else:
                script_path = self._pre_judging_script_cache[task_id]

            # Check if we have multipart files
            if not hasattr(self.request, 'files') or 'output' not in self.request.files:
                sys.stdout.write("No output file found in request\n")
                sys.stdout.flush()
                return body

            # Get the output file (contestant output)
            output_files = self.request.files.get('output', [])
            if not output_files:
                sys.stdout.write("No output file in multipart data\n")
                sys.stdout.flush()
                return body

            contestant_output = output_files[0]['body']

            # Write contestant output to temporary file
            contestant_output_file = tempfile.NamedTemporaryFile(mode='wb', suffix='_contestant_output', delete=False)
            contestant_output_file.write(contestant_output)
            contestant_output_file.close()

            # Create temporary file for submission.csv output
            submission_file = tempfile.NamedTemporaryFile(mode='wb', suffix='_submission.csv', delete=False)
            submission_file.close()

            # Run the preprocessing script
            result = subprocess.run(
                ['python3', script_path, contestant_output_file.name, submission_file.name],
                capture_output=True,
                timeout=30  # 30 second timeout for script execution
            )

            if result.returncode != 0:
                error_msg = result.stderr.decode('utf-8') if result.stderr else 'Unknown error'
                sys.stdout.write(f"Preprocessing script failed: {error_msg}\n")
                sys.stdout.flush()
                return body

            # Read the generated submission.csv
            with open(submission_file.name, 'rb') as f:
                submission_content = f.read()

            # Replace the output file with submission.csv
            modified_files = dict(self.request.files)
            modified_files['output'] = [{
                'filename': 'submission.csv',
                'content_type': 'text/csv',
                'body': submission_content
            }]

            # Rebuild the multipart body
            content_type = self.request.headers.get('Content-Type', '')
            processed_body = self._rebuild_multipart_body(
                modified_files,
                self.request.body_arguments,
                content_type
            )

            return processed_body if processed_body else body

        except Exception as e:
            sys.stdout.write(f"Error in preprocessing: {str(e)}\n")
            sys.stdout.flush()
            import traceback
            traceback.print_exc()
            # Return original body if any error occurs
            return body

        finally:
            # Clean up temporary files
            if contestant_output_file and os.path.exists(contestant_output_file.name):
                try:
                    os.unlink(contestant_output_file.name)
                except Exception as e:
                    sys.stdout.write(f"Failed to clean up contestant output file: {str(e)}\n")
                    sys.stdout.flush()

            if submission_file and os.path.exists(submission_file.name):
                try:
                    os.unlink(submission_file.name)
                except Exception as e:
                    sys.stdout.write(f"Failed to clean up submission file: {str(e)}\n")
                    sys.stdout.flush()

    async def _forward_request(self, path=''):
        """Forward request to judge API, applying path transformation if needed"""
        # Get environment configuration
        org_slug = os.environ.get('ORGANIZATION_SLUG', '')
        comp_slug = os.environ.get('COMPETITION_SLUG', '')
        base_url = os.environ.get('JUDGE_BASE_URL', '').rstrip('/')

        # Normalize path
        if not path.startswith('/'):
            path = '/' + path

        # Preprocess submission data if this is a submit request
        request_body = self.request.body
        if '/submit' in path:
            request_body = await self._preprocess_submit(path, request_body)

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
                body=request_body if request_body else None,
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

    sys.stdout.write(f"Submission Proxy Server listening on port {port}\n")
    sys.stdout.write(f"Forwarding to: {judge_url}\n")
    sys.stdout.write(f"Organization: {org_slug}\n")
    sys.stdout.write(f"Competition: {comp_slug}\n")
    sys.stdout.flush()

    ioloop.IOLoop.current().start()
