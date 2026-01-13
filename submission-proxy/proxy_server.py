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
- USE_PREJUDGING_SCRIPT_CACHE: Set to "0" to disable caching and download scripts every time (default: "1")
- SESSION_WHITELIST_BYPASS_KEY_FILE: Path to file containing session whitelist bypass key
- SESSION_WHITELIST_BYPASS_KEY: Fallback session whitelist bypass key (if file not found)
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


def get_session_whitelist_bypass_key():
    """Read session whitelist bypass key from secrets file"""
    secret_file = os.environ.get('SESSION_WHITELIST_BYPASS_KEY_FILE', '')
    if secret_file and os.path.exists(secret_file):
        with open(secret_file, 'r') as f:
            return f.read().strip()
    return os.environ.get('SESSION_WHITELIST_BYPASS_KEY', '')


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


def download_file_from_s3(org_slug, comp_slug, task_id, filename):
    """Download a file from S3 bucket

    Args:
        org_slug: Organization slug
        comp_slug: Competition slug
        task_id: Task ID from the request path
        filename: The final part of the S3 key (e.g., 'pre_judging_script', 'test_data')

    Returns:
        Path to the downloaded file
    """
    bucket = os.environ.get('S3_BUCKET', '')

    if not bucket:
        raise ValueError("S3_BUCKET must be set")

    # Build the key: org_slug/comp_slug/task_id/filename
    file_key = f"{org_slug}/{comp_slug}/{task_id}/{filename}"

    s3_client = get_s3_client()

    # Create a temporary file
    temp_file = tempfile.NamedTemporaryFile(mode='w', delete=False)
    temp_path = temp_file.name
    temp_file.close()

    try:
        # Download the file from S3
        s3_client.download_file(bucket, file_key, temp_path)

        # Write the contents to stdout for docker logs
        with open(temp_path, 'r') as f:
            file_contents = f.read()
            sys.stdout.write(f"Downloaded {filename} from S3 (key: {file_key}):\n")
            sys.stdout.write("=" * 80 + "\n")
            sys.stdout.write(file_contents)
            sys.stdout.write("\n" + "=" * 80 + "\n")
            sys.stdout.flush()

        return temp_path
    except Exception as e:
        # Clean up temp file on error
        if os.path.exists(temp_path):
            os.unlink(temp_path)
        raise Exception(f"Failed to download {filename} from S3 (key: {file_key}): {str(e)}")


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

    # Class-level cache for files: {(task_id, filename): file_path}
    _file_cache = {}

    # Session whitelist bypass key (loaded on startup)
    _session_bypass_key = None

    # Path to fallback no-op pre-judging script
    _no_op_script_path = os.path.join(os.path.dirname(__file__), 'no_op.py')

    def _get_cached_file(self, task_id, filename):
        """
        Retrieve a file from S3 with caching support.

        Args:
            task_id: Task ID
            filename: Filename to retrieve (e.g., 'pre_judging_script', 'test_data')

        Returns:
            Path to the cached or downloaded file, or None if file doesn't exist
        """
        # Check if we should use cache (default: yes)
        use_cache = os.environ.get('USE_PREJUDGING_SCRIPT_CACHE', '1') != '0'

        # Create cache key
        cache_key = (task_id, filename)

        # Check if file is already cached
        if use_cache and cache_key in self._file_cache:
            cached_path = self._file_cache[cache_key]
            sys.stdout.write(f"Using cached {filename} for task {task_id}\n")
            sys.stdout.flush()
            return cached_path

        # Get organization and competition slugs from environment
        org_slug = os.environ.get('ORGANIZATION_SLUG', '')
        comp_slug = os.environ.get('COMPETITION_SLUG', '')

        if not org_slug or not comp_slug:
            sys.stdout.write("ORGANIZATION_SLUG and COMPETITION_SLUG must be set\n")
            sys.stdout.flush()
            return None

        # Download file from S3
        try:
            file_path = download_file_from_s3(org_slug, comp_slug, task_id, filename)
            self._file_cache[cache_key] = file_path
            sys.stdout.write(f"Downloaded and cached {filename} for task: {task_id}\n")
            sys.stdout.flush()
            return file_path
        except Exception as e:
            sys.stdout.write(f"Failed to download {filename} for task {task_id}: {str(e)}\n")
            sys.stdout.flush()

            # Use fallback no-op script if this is a pre_judging_script
            if filename == 'pre_judging_script' and os.path.exists(self._no_op_script_path):
                sys.stdout.write(f"Using fallback no-op script for task {task_id}\n")
                sys.stdout.flush()
                return self._no_op_script_path

            return None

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
            Tuple of (processed body (bytes), prejudging_script_output (str), preprocessing_succeeded (bool))
        """
        temp_dir = None
        script_output = ""

        try:
            # Extract task ID from path (e.g., '/task/123/submit' -> '123')
            import re
            match = re.search(r'/task/([^/]+)/submit', path)
            if not match:
                sys.stdout.write(f"Could not extract task ID from path: {path}\n")
                sys.stdout.flush()
                return body, script_output, True  # No script to run, continue with original body

            task_id = match.group(1)

            pre_judging_script_path = self._get_cached_file(task_id, 'pre_judging_script')
            test_data_path = self._get_cached_file(task_id, 'test_data')

            # If no pre-judging script exists (even fallback failed), continue with original body
            # Note: _get_cached_file returns no_op.py as fallback if S3 download fails
            if not pre_judging_script_path:
                return body, script_output, True

            # Check if we have multipart files
            if not hasattr(self.request, 'files') or 'output' not in self.request.files:
                sys.stdout.write("No output file found in request\n")
                sys.stdout.flush()
                return body, script_output, True

            # Get the output file (contestant output)
            output_files = self.request.files.get('output', [])
            if not output_files:
                sys.stdout.write("No output file in multipart data\n")
                sys.stdout.flush()
                return body, script_output, True

            contestant_output = output_files[0]['body']

            # Create a temporary directory for the preprocessing
            temp_dir = tempfile.mkdtemp()
            contestant_output_path = os.path.join(temp_dir, 'contestant_output')
            submission_csv_path = os.path.join(temp_dir, 'submission.csv')

            # Write contestant output to file named "contestant_output"
            with open(contestant_output_path, 'wb') as f:
                f.write(contestant_output)

            # Copy test_data to temp directory if available
            if test_data_path:
                import shutil
                test_data_dest = os.path.join(temp_dir, 'test_data')
                shutil.copy(test_data_path, test_data_dest)
                sys.stdout.write(f"Copied test_data to preprocessing directory\n")
                sys.stdout.flush()

            # Run the preprocessing script
            result = subprocess.run(
                ['python3', pre_judging_script_path],
                cwd=temp_dir,  # Run in temp directory so script finds files
                capture_output=True,
                timeout=30  # 30 second timeout for script execution
            )

            # Capture stdout and stderr output from the script
            script_output = result.stdout.decode('utf-8') if result.stdout else ''
            script_stderr = result.stderr.decode('utf-8') if result.stderr else ''

            if result.returncode != 0:
                # Include stderr in the output if script failed
                if script_stderr:
                    script_output = script_output + '\n\nErrors:\n' + script_stderr if script_output else script_stderr
                sys.stdout.write(f"Prejudging script failed with exit code {result.returncode}\n")
                sys.stdout.flush()
                return body, script_output, False  # Failed, don't forward to judge

            # Read the generated submission.csv
            with open(submission_csv_path, 'rb') as f:
                submission_content = f.read()

            # Log the processed output
            sys.stdout.write("Processed output:\n")
            sys.stdout.write("=" * 80 + "\n")
            sys.stdout.write(submission_content.decode('utf-8'))
            sys.stdout.write("\n" + "=" * 80 + "\n")
            sys.stdout.flush()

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

            return (processed_body if processed_body else body), script_output, True

        except Exception as e:
            error_msg = f"Error in preprocessing: {str(e)}"
            sys.stdout.write(f"{error_msg}\n")
            sys.stdout.flush()
            import traceback
            traceback.print_exc()
            # Include exception in script output and fail preprocessing
            script_output = script_output + f'\n\n{error_msg}' if script_output else error_msg
            return body, script_output, False

        finally:
            # Clean up temporary directory
            if temp_dir and os.path.exists(temp_dir):
                try:
                    import shutil
                    shutil.rmtree(temp_dir)
                except Exception as e:
                    sys.stdout.write(f"Failed to clean up temp directory: {str(e)}\n")
                    sys.stdout.flush()

    def _write_response_with_headers(self, response_headers, body, exclude_content_length=False):
        """
        Write response body and headers, optionally recalculating Content-Length.

        Args:
            response_headers: HTTP headers from the response
            body: Response body (bytes or str)
            exclude_content_length: If True, recalculate Content-Length for modified body
        """
        # Convert body to bytes if it's a string
        if isinstance(body, str):
            body = body.encode('utf-8')

        # Forward response headers
        for name, value in response_headers.get_all():
            if name.lower() in ('transfer-encoding', 'content-encoding'):
                continue
            if exclude_content_length and name.lower() == 'content-length':
                continue
            self.set_header(name, value)

        # Set correct Content-Length if we modified the body
        if exclude_content_length:
            self.set_header('Content-Length', str(len(body)))

        self.write(body)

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
        script_output = ""
        preprocessing_succeeded = True
        if '/submit' in path:
            request_body, script_output, preprocessing_succeeded = await self._preprocess_submit(path, request_body)

            # If prejudging script failed, return error immediately without forwarding to judge
            if not preprocessing_succeeded:
                self.set_status(400)
                error_response = {
                    "error": "Prejudging script failed:",
                    "prejudgingScriptOutput": script_output
                }
                error_body = json.dumps(error_response)
                self.set_header('Content-Type', 'application/json')
                self.set_header('Content-Length', str(len(error_body.encode('utf-8'))))
                self.write(error_body)
                return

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

        # Add session whitelist bypass key header if available
        if self._session_bypass_key:
            headers['X-Session-Whitelist-Bypass-Key'] = self._session_bypass_key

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

            # Forward response
            self.set_status(response.code)

            # If this is a submit request, inject prejudging script output into JSON response
            if '/submit' in path and script_output:
                try:
                    response_data = json.loads(response.body)
                    response_data['prejudgingScriptOutput'] = script_output
                    modified_body = json.dumps(response_data)
                    self._write_response_with_headers(response.headers, modified_body, exclude_content_length=True)
                except (json.JSONDecodeError, ValueError):
                    # If response is not JSON, forward as-is
                    self._write_response_with_headers(response.headers, response.body)
            else:
                self._write_response_with_headers(response.headers, response.body)

        except httpclient.HTTPError as e:
            # Forward error response
            self.set_status(e.code if e.code else 500)
            if e.response and e.response.body:
                # If this is a submit request, inject prejudging script output into error response
                if '/submit' in path and script_output:
                    try:
                        response_data = json.loads(e.response.body)
                        response_data['prejudgingScriptOutput'] = script_output
                        modified_body = json.dumps(response_data)
                        self._write_response_with_headers(e.response.headers, modified_body, exclude_content_length=True)
                    except (json.JSONDecodeError, ValueError):
                        # If response is not JSON, forward as-is
                        self._write_response_with_headers(e.response.headers, e.response.body)
                else:
                    self._write_response_with_headers(e.response.headers, e.response.body)
        except Exception as e:
            # Handle unexpected errors
            self.set_status(500)
            error_response = {"error": str(e)}
            if '/submit' in path and script_output:
                error_response['prejudgingScriptOutput'] = script_output

            error_body = json.dumps(error_response)
            self.set_header('Content-Type', 'application/json')
            self.set_header('Content-Length', str(len(error_body.encode('utf-8'))))
            self.write(error_body)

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

    # Load session whitelist bypass key on startup
    GenericProxyHandler._session_bypass_key = get_session_whitelist_bypass_key()

    app = make_app()
    app.listen(port)

    sys.stdout.write(f"Submission Proxy Server listening on port {port}\n")
    sys.stdout.write(f"Forwarding to: {judge_url}\n")
    sys.stdout.write(f"Organization: {org_slug}\n")
    sys.stdout.write(f"Competition: {comp_slug}\n")
    sys.stdout.write(f"Session bypass key loaded: {'Yes' if GenericProxyHandler._session_bypass_key else 'No'}\n")
    sys.stdout.flush()

    ioloop.IOLoop.current().start()
