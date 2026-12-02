import hashlib

import httpx2 as httpx
import pytest

from examples.client import TRANSFER_CHUNK_BYTES
from examples.download import download_file
from examples.upload import upload_file
from tests.test_mcp import connect
from tests.test_uploads import upload_app as upload_app


class InterruptedBody(httpx.AsyncByteStream):
    def __init__(self, prefix: bytes):
        self.prefix = prefix

    async def __aiter__(self):
        yield self.prefix
        raise httpx.ReadError("Connection interrupted")


@pytest.mark.parametrize("honors_range", [True, False])
async def test_download_retries_and_atomically_publishes(tmp_path, honors_range):
    prefix = b"x" * TRANSFER_CHUNK_BYTES
    tail = b"tail"
    payload = prefix + tail
    checksum = hashlib.sha256(payload).hexdigest()
    destination = tmp_path / "result.zip"
    destination.write_bytes(b"old file")
    offsets = []

    async def handler(request):
        assert destination.read_bytes() == b"old file"
        assert request.headers["Accept-Encoding"] == "identity"
        offsets.append(request.headers.get("Range"))
        if len(offsets) == 1:
            return httpx.Response(200, stream=InterruptedBody(prefix))
        assert request.headers["If-Range"] == f'"{checksum}"'
        if not honors_range:
            return httpx.Response(200, stream=httpx.ByteStream(payload))
        return httpx.Response(
            206,
            headers={"Content-Range": f"bytes {len(prefix)}-{len(payload) - 1}/{len(payload)}"},
            stream=httpx.ByteStream(tail),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        await download_file(
            http,
            {
                "download_url": "https://example.test/test",
                "size_bytes": len(payload),
                "sha256": checksum,
            },
            destination,
        )
    assert offsets == [None, f"bytes={len(prefix)}-"]
    assert destination.read_bytes() == payload
    assert list(tmp_path.iterdir()) == [destination]


@pytest.mark.parametrize("failure", ["checksum", "range", "disconnect"])
async def test_failed_download_preserves_existing_file(tmp_path, failure):
    prefix = b"x" * TRANSFER_CHUNK_BYTES
    payload = prefix + b"good"
    destination = tmp_path / "result.bin"
    destination.write_bytes(b"existing")
    attempts = 0

    async def handler(request):
        nonlocal attempts
        attempts += 1
        if failure == "checksum":
            return httpx.Response(200, stream=httpx.ByteStream(prefix + b"oops"))
        if failure == "range" and "Range" in request.headers:
            return httpx.Response(
                206, headers={"Content-Range": "bytes 0-3/4"}, stream=httpx.ByteStream(b"good")
            )
        return httpx.Response(200, stream=InterruptedBody(prefix if attempts == 1 else b""))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        expected_error = {
            "checksum": "checksum did not match",
            "range": "unexpected byte range",
            "disconnect": "interrupted after 3 attempts",
        }[failure]
        with pytest.raises(RuntimeError, match=expected_error):
            await download_file(
                http,
                {
                    "download_url": "https://example.test/test",
                    "size_bytes": len(payload),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                },
                destination,
            )
    assert attempts == {"checksum": 1, "range": 2, "disconnect": 3}[failure]
    assert destination.read_bytes() == b"existing"
    assert list(tmp_path.iterdir()) == [destination]


async def test_reusable_transfer_client_round_trip(upload_app, tmp_path):
    async with upload_app() as (app, mcp_http, workspace):
        mcp_http.headers["X-Sandbox-Token"] = app.state.services.settings.token
        async with (
            connect(mcp_http) as mcp,
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as transfer_http,
        ):
            for index, payload in enumerate((b"", b"binary\x00data" * TRANSFER_CHUNK_BYTES)):
                source = tmp_path / f"source-{index}"
                source.write_bytes(payload)
                uploaded = await upload_file(
                    mcp, transfer_http, workspace.workspace_id, source, source.name
                )
                result = await mcp.call_tool(
                    "file_export", {"workspace_id": workspace.workspace_id, "path": source.name}
                )
                assert not result.is_error
                destination = tmp_path / f"download-{index}"
                await download_file(transfer_http, result.structured_content, destination)
                assert destination.read_bytes() == payload
                assert uploaded["size_bytes"] == len(payload)
                assert uploaded["sha256"] == hashlib.sha256(payload).hexdigest()
