"""Builder for ``multipart/form-data`` bodies that the proxy forwards to the judge.

A fixed boundary is used because the proxy fully controls both ends of this
body — there is no contestant-supplied content embedded in the part headers
that could collide with the boundary.
"""

from typing import Dict, Iterable, List, Mapping, Union

BOUNDARY = "ProxyBoundary"
CONTENT_TYPE = f"multipart/form-data; boundary={BOUNDARY}"


FilePart = Mapping[str, Union[str, bytes]]
"""Shape: ``{"filename": str, "content_type": str, "body": bytes}``."""


def build_body(
    files: Mapping[str, Iterable[FilePart]],
    arguments: Mapping[str, Iterable[Union[str, bytes]]],
) -> bytes:
    """Assemble a multipart body from ``files`` and form ``arguments``.

    Args:
        files: Mapping of field name to a list of file parts.
        arguments: Mapping of field name to a list of scalar values
            (str or bytes — bytes pass through unchanged).

    Returns:
        Encoded multipart body. Pair with :data:`CONTENT_TYPE` as the
        ``Content-Type`` header.
    """
    chunks: List[bytes] = []

    for field_name, file_list in files.items():
        for file_info in file_list:
            chunks.append(_file_part(field_name, file_info))

    for field_name, values in arguments.items():
        for value in values:
            chunks.append(_argument_part(field_name, value))

    chunks.append(f"--{BOUNDARY}--\r\n".encode())
    return b"".join(chunks)


def _file_part(field_name: str, file_info: FilePart) -> bytes:
    header = (
        f"--{BOUNDARY}\r\n"
        f'Content-Disposition: form-data; name="{field_name}"; '
        f'filename="{file_info["filename"]}"\r\n'
        f'Content-Type: {file_info["content_type"]}\r\n\r\n'
    ).encode()
    body = file_info["body"]
    if not isinstance(body, (bytes, bytearray)):
        raise TypeError(f"file body for field {field_name!r} must be bytes")
    return header + bytes(body) + b"\r\n"


def _argument_part(field_name: str, value: Union[str, bytes]) -> bytes:
    header = (
        f"--{BOUNDARY}\r\n"
        f'Content-Disposition: form-data; name="{field_name}"\r\n\r\n'
    ).encode()
    payload = value if isinstance(value, (bytes, bytearray)) else value.encode("utf-8")
    return header + bytes(payload) + b"\r\n"
