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
import logging
from tornado import web, ioloop, httpclient
import boto3
from botocore.client import Config

# Configure logging to stdout for Docker logs
logging.basicConfig(
    level=logging.INFO,
    format='[%(asctime)s] %(levelname)s - %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger(__name__)


def load_secret(file_env_var, fallback_env_var=''):
    """Load secret from file (preferred) or environment variable fallback

    Args:
        file_env_var: Environment variable containing path to secret file
        fallback_env_var: Environment variable containing fallback value if file not found

    Returns:
        Secret value from file or fallback, or empty string if neither found
    """
    secret_file = os.environ.get(file_env_var, '')
    if secret_file and os.path.exists(secret_file):
        with open(secret_file, 'r') as f:
            return f.read().strip()
    return os.environ.get(fallback_env_var, '')


def get_s3_client():
    """Create and return S3 client configured from environment variables"""
    s3_url = os.environ.get('S3_URL', '').rstrip('/')
    access_key_id = os.environ.get('S3_ACCESS_KEY_ID', '')
    secret_access_key = load_secret('S3_ACCESS_KEY_FILE', 'S3_SECRET_ACCESS_KEY')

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
        logger.info(f"Downloaded {filename} from S3 (key: {file_key})")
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
        logger.debug(f"Received OPTIONS request to path: {path}")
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
            logger.info(f"Using cached {filename} for task {task_id}")
            return cached_path

        # Get organization and competition slugs from environment (validated at startup)
        org_slug = os.environ.get('ORGANIZATION_SLUG')
        comp_slug = os.environ.get('COMPETITION_SLUG')

        # Download file from S3
        try:
            file_path = download_file_from_s3(org_slug, comp_slug, task_id, filename)
            self._file_cache[cache_key] = file_path
            logger.info(f"Downloaded and cached {filename} for task: {task_id}")
            return file_path
        except Exception as e:
            logger.warning(f"Failed to download {filename} for task {task_id}: {str(e)}")
            return None

    def _copy_data_file_to_dir(self, file_path, dest_dir, filename):
        """Copy a data file to the destination directory if it exists.

        Args:
            file_path: Path to the source file (or None if not available)
            dest_dir: Destination directory
            filename: Name for the file in the destination directory

        Returns:
            True if file was copied, False if file_path was None
        """
        if not file_path:
            return False
        import shutil
        dest_path = os.path.join(dest_dir, filename)
        shutil.copy(file_path, dest_path)
        logger.info(f"Copied {filename} to preprocessing directory")
        return True

    def _inject_script_output(self, body, script_output):
        """Inject prejudging script output into JSON response if possible

        Args:
            body: Response body (bytes or str)
            script_output: Script output to inject

        Returns:
            Modified body with script output injected, or original if not JSON
        """
        if not script_output:
            return body

        try:
            # Convert to string if bytes
            body_str = body.decode('utf-8') if isinstance(body, bytes) else body
            data = json.loads(body_str)
            data['prejudgingScriptOutput'] = script_output
            return json.dumps(data)
        except (json.JSONDecodeError, ValueError, UnicodeDecodeError):
            # If response is not JSON or can't be decoded, return original
            return body

    def _rebuild_multipart_body(self, files_dict, arguments_dict):
        """Rebuild multipart form data body from files and arguments

        Uses hardcoded boundary 'ProxyBoundary' since we control the format.
        """
        boundary = 'ProxyBoundary'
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

    async def _fetch_file_from_jupyter(self, jupyter_base_url, file_path):
        """Fetch a file from Jupyter server with authentication

        Note: Jupyter uses cookie-based authentication, not Bearer tokens.
        We forward the oauth_tokens cookie from the original request.
        """
        from urllib.parse import quote
        # URL encode the file path to handle special characters and spaces
        encoded_path = quote(file_path)
        url = f"{jupyter_base_url}files/{encoded_path}"
        logger.info(f"Fetching file from Jupyter: {file_path}")

        # Extract and forward the oauth_tokens cookie for authentication
        cookie_header = self.request.headers.get('Cookie', '')
        headers = {'Cookie': cookie_header} if cookie_header else {}

        http_client = httpclient.AsyncHTTPClient()
        request = httpclient.HTTPRequest(
            url=url,
            method='GET',
            headers=headers,
            validate_cert=False,
            follow_redirects=False,  # Don't follow redirects - if we get a redirect, auth failed
            request_timeout=120.0  # 120 second timeout for large files
        )

        try:
            response = await http_client.fetch(request)
        except httpclient.HTTPError as e:
            # Check if we got a redirect (302) - this means authentication failed
            if e.code == 302:
                logger.error("Got 302 redirect when fetching file - authentication failed")
                raise Exception(f"Failed to fetch file from Jupyter: authentication failed (got redirect to login)")
            # Provide clear error message with HTTP status
            logger.error(f"HTTP error fetching '{file_path}': {e.code} {e.message}")
            raise Exception(f"Failed to fetch file '{file_path}' from Jupyter (HTTP {e.code}): {e.message}")
        except Exception as e:
            # Catch size limit errors and other exceptions
            error_msg = str(e)
            if "Content-Length too long" in error_msg or "max_body_size" in error_msg:
                logger.error(f"File '{file_path}' exceeds maximum size limit")
                raise Exception(f"File '{file_path}' exceeds maximum size limit of 1GB")
            # Log and re-raise with file context
            logger.error(f"Error fetching '{file_path}': {error_msg}")
            raise Exception(f"Failed to fetch file '{file_path}' from Jupyter: {error_msg}")

        logger.info(f"Fetched {len(response.body)} bytes from Jupyter")
        return response.body

    async def _preprocess_submit(self, path, body):
        """
        Preprocess submission data before forwarding to judge.
        Downloads and executes a Python script from S3 to process the submission.
        Scripts are cached after first download.

        Args:
            path: The request path (e.g., '/task/{taskId}/submit')
            body: The request body (bytes - JSON with file paths)

        Returns:
            Tuple of (processed body (bytes), content_type (str), prejudging_script_output (str), preprocessing_succeeded (bool))
        """
        temp_dir = None
        script_output = ""

        try:
            # Parse JSON payload with file paths
            payload = json.loads(body.decode('utf-8'))
            logger.info(f"Processing submission - sourceCodePath: {payload['sourceCodePath']}, outputPath: {payload['outputPath']}")

            # Use configured Jupyter base URL (validated at startup)
            jupyter_base_url = os.environ.get('JUPYTER_BASE_URL')

            # Fetch files from Jupyter with authentication (uses cookies from request)
            source_content = await self._fetch_file_from_jupyter(
                jupyter_base_url, payload['sourceCodePath'])
            output_content = await self._fetch_file_from_jupyter(
                jupyter_base_url, payload['outputPath'])

            # Validate source code size (35KB limit)
            source_size = len(source_content)
            max_source_size = int(35e3)  # 35KB
            if source_size > max_source_size:
                error_msg = f"Source code file '{payload['sourceCodePath']}' is too large ({source_size / 1e3:.1f}KB). Maximum allowed is 35KB."
                logger.error(error_msg)
                raise Exception(error_msg)

            # Populate request.files for downstream processing
            self.request.files = {
                'sourceCode': [{'filename': payload['sourceCodePath'].split('/')[-1],
                              'content_type': 'application/octet-stream',
                              'body': source_content}],
                'output': [{'filename': payload['outputPath'].split('/')[-1],
                           'content_type': 'application/octet-stream',
                           'body': output_content}]
            }

            # Populate body_arguments
            self.request.body_arguments = {}
            if payload.get('note'):
                self.request.body_arguments['note'] = [payload['note'].encode('utf-8')]

            # Extract task ID from path
            import re
            match = re.search(r'/task/([^/]+)/submit', path)
            if not match:
                logger.warning(f"Could not extract task ID from path: {path}")
                # Build multipart and return without preprocessing
                content_type = 'multipart/form-data; boundary=ProxyBoundary'
                body = self._rebuild_multipart_body(self.request.files, self.request.body_arguments)
                return body, content_type, script_output, True

            task_id = match.group(1)
            pre_judging_script_path = self._get_cached_file(task_id, 'pre_judging_script')
            test_data_path = self._get_cached_file(task_id, 'test_data')
            train_data_path = self._get_cached_file(task_id, 'train_data')

            # If no pre-judging script, use fallback no-op script
            if not pre_judging_script_path:
                if os.path.exists(self._no_op_script_path):
                    logger.info(f"Using fallback no-op script for task {task_id}")
                    pre_judging_script_path = self._no_op_script_path
                else:
                    logger.info(f"No pre-judging script for task {task_id}")
                    content_type = 'multipart/form-data; boundary=ProxyBoundary'
                    body = self._rebuild_multipart_body(self.request.files, self.request.body_arguments)
                    return body, content_type, script_output, True

            # Get the contestant output file
            contestant_output = self.request.files['output'][0]['body']

            # Create a temporary directory for the preprocessing
            temp_dir = tempfile.mkdtemp()
            contestant_output_path = os.path.join(temp_dir, 'contestant_output')
            submission_csv_path = os.path.join(temp_dir, 'submission.csv')

            # Write contestant output to file named "contestant_output"
            with open(contestant_output_path, 'wb') as f:
                f.write(contestant_output)

            # Copy data files to temp directory if available
            self._copy_data_file_to_dir(test_data_path, temp_dir, 'test_data')
            self._copy_data_file_to_dir(train_data_path, temp_dir, 'train_data')

            # Run the preprocessing script
            logger.info(f"Executing pre-judging script for task {task_id}")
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
                logger.error(f"Prejudging script failed with exit code {result.returncode}")
                return body, 'application/json', script_output, False  # Failed, don't forward to judge

            # Read the generated submission.csv
            with open(submission_csv_path, 'rb') as f:
                submission_content = f.read()

            # Validate submission.csv size (50MB limit)
            submission_size = len(submission_content)
            max_submission_size = int(5e7)  # 50MB
            if submission_size > max_submission_size:
                error_msg = f"Generated submission.csv is too large ({submission_size / 1e6:.1f}MB). Maximum allowed is 50MB."
                logger.error(error_msg)
                # Return error without forwarding to judge
                return body, 'application/json', script_output + f'\n\n{error_msg}' if script_output else error_msg, False

            logger.info(f"Pre-judging script completed successfully, generated {len(submission_content)} bytes")

            # Replace the output file with submission.csv
            modified_files = dict(self.request.files)
            modified_files['output'] = [{
                'filename': 'submission.csv',
                'content_type': 'text/csv',
                'body': submission_content
            }]

            # Rebuild the multipart body
            content_type = 'multipart/form-data; boundary=ProxyBoundary'
            processed_body = self._rebuild_multipart_body(
                modified_files,
                self.request.body_arguments
            )

            return (processed_body if processed_body else body), content_type, script_output, True

        except Exception as e:
            error_msg = f"Error in preprocessing: {str(e)}"
            logger.error(error_msg, exc_info=True)
            # Include exception in script output and fail preprocessing
            script_output = script_output + f'\n\n{error_msg}' if script_output else error_msg
            return body, 'application/json', script_output, False

        finally:
            # Clean up temporary directory
            if temp_dir and os.path.exists(temp_dir):
                try:
                    import shutil
                    shutil.rmtree(temp_dir)
                except Exception as e:
                    logger.warning(f"Failed to clean up temp directory: {str(e)}")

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
        multipart_content_type = None
        script_output = ""
        preprocessing_succeeded = True
        if '/submit' in path:
            request_body, multipart_content_type, script_output, preprocessing_succeeded = await self._preprocess_submit(path, request_body)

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

        # Update Content-Type if we preprocessed a submission (converted JSON to multipart)
        if '/submit' in path and multipart_content_type:
            headers['Content-Type'] = multipart_content_type
            logger.debug(f"Updated Content-Type to: {multipart_content_type}")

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

            # Inject prejudging script output if this is a submit request
            if '/submit' in path and script_output:
                modified_body = self._inject_script_output(response.body, script_output)
                self._write_response_with_headers(response.headers, modified_body, exclude_content_length=True)
            else:
                self._write_response_with_headers(response.headers, response.body)

        except httpclient.HTTPError as e:
            # Forward error response from judge
            logger.error(f"Judge API returned error {e.code}: {e.message}")
            self.set_status(e.code if e.code else 500)

            if e.response and e.response.body:
                # Forward response body with optional script output injection
                if '/submit' in path and script_output:
                    modified_body = self._inject_script_output(e.response.body, script_output)
                    self._write_response_with_headers(e.response.headers, modified_body, exclude_content_length=True)
                else:
                    self._write_response_with_headers(e.response.headers, e.response.body)
            else:
                # No response body from judge
                if e.code == 304:
                    # 304 Not Modified must not have a body
                    return

                # Create error response for other codes without body
                error_body = self._inject_script_output(
                    json.dumps({"error": e.message or "Request failed"}),
                    script_output if '/submit' in path else ''
                )
                self.set_header('Content-Type', 'application/json')
                self.set_header('Content-Length', str(len(error_body.encode('utf-8'))))
                self.write(error_body)

        except Exception as e:
            # Handle unexpected errors
            logger.error(f"Unexpected error: {str(e)}", exc_info=True)
            self.set_status(500)
            error_body = self._inject_script_output(
                json.dumps({"error": str(e)}),
                script_output if '/submit' in path else ''
            )
            self.set_header('Content-Type', 'application/json')
            self.set_header('Content-Length', str(len(error_body.encode('utf-8'))))
            self.write(error_body)

    async def get(self, path=''):
        await self._forward_request(path)

    async def post(self, path=''):
        logger.debug(f"POST request to {path}, body size: {len(self.request.body) if self.request.body else 0} bytes")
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
    # Set max body size to 1GB (default is 100MB)
    # This allows large submission files to be uploaded
    max_body_size = int(1e9)  # 1GB in bytes

    return web.Application([
        (r"/health", HealthHandler),
        (r"/(.*)", GenericProxyHandler),
    ], max_body_size=max_body_size, max_buffer_size=max_body_size)


def validate_environment():
    """Validate required environment variables at startup

    Raises:
        ValueError: If any required environment variable is missing
    """
    required_vars = [
        'JUDGE_BASE_URL',
        'ORGANIZATION_SLUG',
        'COMPETITION_SLUG',
        'JUPYTER_BASE_URL',
        'S3_URL',
        'S3_BUCKET',
        'S3_ACCESS_KEY_ID'
    ]

    missing = [var for var in required_vars if not os.environ.get(var)]
    if missing:
        raise ValueError(f"Missing required environment variables: {', '.join(missing)}")


def main():
    # Validate environment before starting
    try:
        validate_environment()
    except ValueError as e:
        logger.critical(f"Environment validation failed: {e}")
        sys.exit(1)

    # Configure AsyncHTTPClient to support 1GB responses (matches incoming request limit)
    # Default is 100MB which causes "Content-Length too long" errors for large files
    httpclient.AsyncHTTPClient.configure(
        "tornado.simple_httpclient.SimpleAsyncHTTPClient",
        max_body_size=int(1e9)  # 1GB in bytes
    )
    logger.info("Configured AsyncHTTPClient with max_body_size=1GB")

    port = int(os.environ.get('PROXY_PORT', 9000))
    judge_url = os.environ.get('JUDGE_BASE_URL')
    org_slug = os.environ.get('ORGANIZATION_SLUG')
    comp_slug = os.environ.get('COMPETITION_SLUG')

    # Load session whitelist bypass key on startup
    GenericProxyHandler._session_bypass_key = load_secret('SESSION_WHITELIST_BYPASS_KEY_FILE', 'SESSION_WHITELIST_BYPASS_KEY')

    app = make_app()
    app.listen(port)

    logger.info(f"Submission Proxy Server listening on port {port}")
    logger.info(f"Forwarding to: {judge_url}")
    logger.info(f"Organization: {org_slug}")
    logger.info(f"Competition: {comp_slug}")
    logger.info(f"Session bypass key loaded: {'Yes' if GenericProxyHandler._session_bypass_key else 'No'}")

    ioloop.IOLoop.current().start()


if __name__ == "__main__":
    main()
