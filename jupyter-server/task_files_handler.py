import asyncio
import json
import os
import tempfile
import zipfile
from dataclasses import asdict, dataclass, field
from email.message import Message
from pathlib import Path, PurePosixPath
from typing import List, Optional
from urllib.parse import urlencode

from tornado import web
from tornado.httpclient import AsyncHTTPClient, HTTPError, HTTPRequest
from jupyter_server.base.handlers import JupyterHandler


@dataclass
class TaskFilesDownload:
    taskID: str
    folder: str
    state: str = 'running'
    bytesWritten: int = 0
    files: List[str] = field(default_factory=list)
    error: Optional[str] = None


class TaskFilesDownloadError(Exception):
    pass


class TaskFilesHandler(JupyterHandler):
    _CATEGORY_NOT_READABLE_STATUS_CODES = (401, 403, 404)
    _LIST_TIMEOUT_S = 30.0
    _FILE_TIMEOUT_S = 3600.0
    _FILE_MAX_BYTES = int(100e9)
    _DEVICE_COOKIE_NAME = 'Device'

    _download: Optional[TaskFilesDownload] = None
    _download_task: Optional[asyncio.Task] = None

    @web.authenticated
    def get(self, task_id):
        download = TaskFilesHandler._download
        if download is None or download.taskID != task_id:
            raise web.HTTPError(404, 'No download was started for this task.')
        self.set_header('Content-Type', 'application/json')
        self.finish(json.dumps(asdict(download)))

    @web.authenticated
    async def post(self, task_id):
        request_body = json.loads(self.request.body or b'{}')
        overwrite = request_body.get('overwrite', False)

        running_download = TaskFilesHandler._download
        if running_download is not None and running_download.state == 'running':
            self._finish_json(409, {'message': 'Another download is running.', 'existing': []})
            return

        folder_name = f'task-{task_id}'
        folder = Path(self.contents_manager.root_dir) / folder_name
        existing = self._list_file_names(folder)
        if existing and not overwrite:
            self._finish_json(409, {'message': f'The folder {folder_name} already has files.', 'existing': existing})
            return

        folder.mkdir(exist_ok=True)
        download = TaskFilesDownload(taskID=task_id, folder=folder_name)
        TaskFilesHandler._download = download
        proxy_headers = self._build_proxy_headers()
        proxy_url = os.environ.get('PROXY_URL', '').rstrip('/')
        TaskFilesHandler._download_task = asyncio.create_task(
            self._run_download(download, folder, proxy_url, proxy_headers)
        )
        self._finish_json(202, asdict(download))

    def _finish_json(self, status, payload):
        self.set_status(status)
        self.set_header('Content-Type', 'application/json')
        self.finish(json.dumps(payload))

    @staticmethod
    def _list_file_names(folder):
        if not folder.is_dir():
            return []
        file_names = [entry.name for entry in folder.iterdir()]
        return sorted(file_names)

    def _build_proxy_headers(self):
        identity_provider = self.settings.get('identity_provider')
        access_token = identity_provider._tokens['access_token']
        headers = {'Authorization': f'Bearer {access_token}'}
        device_cookie = self.request.cookies.get(self._DEVICE_COOKIE_NAME)
        if device_cookie is not None:
            headers['Cookie'] = f'{self._DEVICE_COOKIE_NAME}={device_cookie.coded_value}'
        return headers

    @classmethod
    async def _run_download(cls, download, folder, proxy_url, proxy_headers):
        try:
            categories = await cls._fetch_categories(download.taskID, proxy_url, proxy_headers)
            for category in categories:
                await cls._download_category(download, folder, category, proxy_url, proxy_headers)
            download.state = 'done'
        except TaskFilesDownloadError as e:
            download.state = 'failed'
            download.error = str(e)
        except Exception as e:
            download.state = 'failed'
            download.error = f'The download stopped: {e}'
        finally:
            cls._remove_empty_folder(folder)

    @staticmethod
    def _remove_empty_folder(folder):
        folder_has_entries = any(folder.iterdir())
        if not folder_has_entries:
            folder.rmdir()

    @classmethod
    async def _fetch_categories(cls, task_id, proxy_url, proxy_headers):
        request = HTTPRequest(
            url=f'{proxy_url}/task/{task_id}/contestantFiles',
            headers=proxy_headers,
            request_timeout=cls._LIST_TIMEOUT_S,
        )
        try:
            response = await AsyncHTTPClient().fetch(request)
        except HTTPError as e:
            refusal_body = e.response.body if e.response else b''
            raise TaskFilesDownloadError(_read_error_message(refusal_body, e)) from e
        return json.loads(response.body)

    @classmethod
    async def _download_category(cls, download, folder, category, proxy_url, proxy_headers):
        query = urlencode({'file_category': category})
        temp_fd, temp_name = tempfile.mkstemp(prefix=f'.{category}.', dir=folder)
        temp_path = Path(temp_name)
        try:
            with os.fdopen(temp_fd, 'wb') as temp_file:
                def write_chunk(chunk):
                    temp_file.write(chunk)
                    download.bytesWritten += len(chunk)

                request = HTTPRequest(
                    url=f'{proxy_url}/task/{download.taskID}/file-content?{query}',
                    headers=proxy_headers,
                    request_timeout=cls._FILE_TIMEOUT_S,
                    streaming_callback=write_chunk,
                )
                file_client = AsyncHTTPClient(force_instance=True, max_body_size=cls._FILE_MAX_BYTES)
                try:
                    response = await file_client.fetch(request)
                except HTTPError as e:
                    if e.code in cls._CATEGORY_NOT_READABLE_STATUS_CODES:
                        return
                    # workaround: with streaming_callback, Tornado sends the body of an error response to the callback, so it is in the temp file
                    temp_file.flush()
                    refusal_body = temp_path.read_bytes()
                    raise TaskFilesDownloadError(_read_error_message(refusal_body, e)) from e
                finally:
                    file_client.close()

            file_name = _read_file_name(response.headers.get('Content-Disposition', ''), category)
            os.replace(temp_path, folder / file_name)
            download.files.append(file_name)
        finally:
            temp_path.unlink(missing_ok=True)


class ExtractHandler(JupyterHandler):
    @web.authenticated
    async def post(self):
        request_body = json.loads(self.request.body or b'{}')
        overwrite = request_body.get('overwrite', False)
        root = Path(self.contents_manager.root_dir).resolve()
        archive = (root / request_body.get('path', '')).resolve()
        if not archive.is_relative_to(root) or not archive.is_file():
            self._finish_json(400, {'message': 'The archive is not a file in your home.'})
            return

        try:
            with zipfile.ZipFile(archive) as zip_file:
                entry_names = zip_file.namelist()
        except zipfile.BadZipFile:
            self._finish_json(400, {'message': 'The file is not a zip archive.'})
            return

        unsafe_entries = [name for name in entry_names if _leaves_folder(name)]
        if unsafe_entries:
            self._finish_json(400, {'message': f'The archive has an entry outside its folder: {unsafe_entries[0]}'})
            return

        target_folder = archive.parent
        existing = [name for name in entry_names if (target_folder / name).is_file()]
        if existing and not overwrite:
            self._finish_json(409, {'message': 'Some files of the archive already exist.', 'existing': existing})
            return

        overwrite_flag = '-o' if overwrite else '-n'
        unzip = await asyncio.create_subprocess_exec(
            'unzip', '-q', overwrite_flag, str(archive), '-d', str(target_folder),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        unzip_output, _ = await unzip.communicate()
        if unzip.returncode != 0:
            self.log.error('unzip failed for %s: %s', archive, unzip_output.decode('utf-8', errors='replace'))
            self._finish_json(500, {'message': 'The archive could not be extracted.'})
            return

        self._finish_json(200, {'extracted': len(entry_names)})

    def _finish_json(self, status, payload):
        self.set_status(status)
        self.set_header('Content-Type', 'application/json')
        self.finish(json.dumps(payload))


def _leaves_folder(entry_name):
    entry_path = PurePosixPath(entry_name)
    return entry_path.is_absolute() or '..' in entry_path.parts


def _read_file_name(content_disposition, category):
    header = Message()
    header['Content-Disposition'] = content_disposition
    file_name = header.get_filename()
    if not file_name:
        return category
    return PurePosixPath(file_name).name


def _read_error_message(refusal_body, http_error):
    try:
        refusal = json.loads(refusal_body)
    except ValueError:
        return f'The judge answered {http_error.code}.'
    if not isinstance(refusal, dict):
        return f'The judge answered {http_error.code}.'
    return refusal.get('message') or refusal.get('error') or f'The judge answered {http_error.code}.'
