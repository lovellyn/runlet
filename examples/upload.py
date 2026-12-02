"""Upload a local file: python -m examples.upload WORKSPACE_ID SOURCE DESTINATION."""

import argparse
import asyncio
import hashlib
import json
import os
from contextlib import aclosing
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


def _fingerprint(path: Path) -> tuple[int, str]:
    digest, size = hashlib.sha256(), 0
    with path.open("rb") as source:
        while chunk := source.read(1_048_576):
            digest.update(chunk)
            size += len(chunk)
    return size, digest.hexdigest()


async def upload_file(
    client: Client,
    http: httpx.AsyncClient,
    workspace_id: str,
    source: Path,
    destination: str,
    *,
    overwrite: bool = False,
) -> dict:
    """Stream a local file through the caller's reusable transfer client."""
    check_transfer_client(http)
    size, checksum = await asyncio.to_thread(_fingerprint, source)
    upload = data(
        await client.call_tool(
            "file_upload",
            {
                "workspace_id": workspace_id,
                "path": destination,
                "size_bytes": size,
                "sha256": checksum,
                "overwrite": overwrite,
            },
        )
    )

    async def chunks():
        with source.open("rb") as stream:
            while chunk := await asyncio.to_thread(stream.read, TRANSFER_CHUNK_BYTES):
                yield chunk

    try:
        async with aclosing(chunks()) as body:
            response = await http.put(
                upload["upload_url"],
                headers={"Content-Type": "application/octet-stream", "Content-Length": str(size)},
                content=body,
                follow_redirects=False,
            )
    except httpx.TransportError:
        raise RuntimeError(
            "Upload connection failed; inspect the destination before retrying"
        ) from None
    if response.status_code != 201:
        raise RuntimeError(f"Upload failed with HTTP {response.status_code}")
    result = response.json()
    if result != {"path": destination, "size_bytes": size, "sha256": checksum}:
        raise RuntimeError("Upload response did not match the requested file")
    return result


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace_id")
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", help="Workspace-relative destination path")
    parser.add_argument("--overwrite", action="store_true")
    arguments = parser.parse_args()
    url = os.getenv("SANDBOX_URL", "http://localhost:8000/mcp")
    async with (
        httpx.AsyncClient(
            headers=connection_headers(), timeout=httpx.Timeout(120, connect=10)
        ) as http,
        transfer_http_client() as transfer_http,
    ):
        async with Client(
            streamable_http_client(url, http_client=http),
            mode=LATEST_MODERN_VERSION,
            cache=None,
        ) as client:
            result = await upload_file(
                client,
                transfer_http,
                arguments.workspace_id,
                arguments.source,
                arguments.destination,
                overwrite=arguments.overwrite,
            )
            print(json.dumps(result))


if __name__ == "__main__":
    asyncio.run(main())
