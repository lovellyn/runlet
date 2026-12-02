"""Download an export: python -m examples.download WORKSPACE_ID SOURCE DESTINATION."""

import argparse
import asyncio
import hashlib
import json
import os
import tempfile
from pathlib import Path

import httpx2 as httpx
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.types.version import LATEST_MODERN_VERSION

from examples.client import (
    TRANSFER_CHUNK_BYTES,
    check_transfer_client,
    connection_headers,
    data,
    transfer_http_client,
)

DOWNLOAD_ATTEMPTS = 3


async def download_file(http: httpx.AsyncClient, export: dict, destination: Path) -> None:
    """Download one immutable export, resuming interrupted reads before publishing it."""
    check_transfer_client(http)
    size = export["size_bytes"]
    checksum = export["sha256"]
    digest = hashlib.sha256()
    offset = 0

    temporary = tempfile.NamedTemporaryFile(mode="wb", dir=destination.parent, delete=False)
    try:
        with temporary as stream:

            def write_chunk(chunk: bytes) -> None:
                stream.write(chunk)
                digest.update(chunk)

            for _ in range(DOWNLOAD_ATTEMPTS):
                headers = {"Accept-Encoding": "identity"}
                if offset:
                    headers["Range"] = f"bytes={offset}-"
                    headers["If-Range"] = f'"{checksum}"'
                try:
                    async with http.stream(
                        "GET", export["download_url"], headers=headers, follow_redirects=False
                    ) as response:
                        if response.status_code == 206:
                            expected = f"bytes {offset}-{size - 1}/{size}"
                            if not offset or response.headers.get("Content-Range") != expected:
                                raise RuntimeError("Download returned an unexpected byte range")
                        elif response.status_code == 200:
                            if offset:
                                # A gateway may ignore Range. Use the full response from byte zero.
                                await asyncio.to_thread(stream.seek, 0)
                                await asyncio.to_thread(stream.truncate)
                                digest = hashlib.sha256()
                                offset = 0
                        else:
                            raise RuntimeError(f"Download failed with HTTP {response.status_code}")
                        if (
                            response.headers.get("Content-Encoding", "identity").lower()
                            != "identity"
                        ):
                            raise RuntimeError("Download returned an encoded response")
                        async for chunk in response.aiter_raw(chunk_size=TRANSFER_CHUNK_BYTES):
                            if offset + len(chunk) > size:
                                raise RuntimeError("Download exceeded the advertised file size")
                            await asyncio.to_thread(write_chunk, chunk)
                            offset += len(chunk)
                except (httpx.NetworkError, httpx.TimeoutException, httpx.RemoteProtocolError):
                    if not offset or offset < size:
                        continue
                if offset == size:
                    break
            else:
                raise RuntimeError(f"Download interrupted after {DOWNLOAD_ATTEMPTS} attempts")

            if digest.hexdigest() != checksum:
                raise RuntimeError("Download checksum did not match the export")
        os.replace(temporary.name, destination)
    finally:
        await asyncio.to_thread(Path(temporary.name).unlink, missing_ok=True)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace_id")
    parser.add_argument("source", help="Workspace-relative file path")
    parser.add_argument("destination", type=Path, help="Local destination file")
    arguments = parser.parse_args()
    url = os.getenv("SANDBOX_URL", "http://localhost:8000/mcp")

    async with (
        httpx.AsyncClient(
            headers=connection_headers(), timeout=httpx.Timeout(120, connect=10)
        ) as http,
        transfer_http_client() as transfer_http,
        Client(
            streamable_http_client(url, http_client=http),
            mode=LATEST_MODERN_VERSION,
            cache=None,
        ) as client,
    ):
        export = data(
            await client.call_tool(
                "file_export", {"workspace_id": arguments.workspace_id, "path": arguments.source}
            )
        )
        await download_file(transfer_http, export, arguments.destination)
        print(
            json.dumps(
                {
                    "path": str(arguments.destination),
                    "size_bytes": export["size_bytes"],
                    "sha256": export["sha256"],
                }
            )
        )


if __name__ == "__main__":
    asyncio.run(main())
