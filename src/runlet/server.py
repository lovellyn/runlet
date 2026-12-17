"""Authenticated Streamable HTTP MCP server."""

import base64
import hmac
import json
import os
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from importlib.metadata import version
from typing import Annotated, Any, Literal

import uvicorn
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecurityMiddleware, TransportSecuritySettings
from mcp.types import AudioContent, CallToolResult, ImageContent, TextContent, ToolAnnotations
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from . import audio
from .config import DEFAULT_STATUS_WAIT_SECONDS, Settings
from .exports import DOWNLOAD_PATH, Exports
from .files import Files
from .images import (
    DEFAULT_IMAGE_DIMENSION,
    MAX_CONCURRENT_IMAGES,
    MAX_IMAGE_BYTES,
    MAX_IMAGE_DIMENSION,
    MAX_IMAGE_OUTPUT_BYTES,
    MAX_IMAGE_PIXELS,
)
from .jobs import MAX_ACTION_WAIT_SECONDS, MAX_STDIN_BYTES, OUTPUT_BATCH_SECONDS, Jobs, WaitFor
from .uploads import UPLOAD_PATH, Uploads
from .workspaces import Workspaces

APP_VERSION = version("runlet")
MCP_VERSION = version("mcp")

# Annotated keeps the SDK's object output schema when returning an explicit result.
JsonResult = Annotated[CallToolResult, dict[str, Any]]


def _json_result(data: dict[str, Any]) -> CallToolResult:
    return CallToolResult(content=[], structured_content=data)


class SandboxTokenMiddleware:
    """Authenticate tool access independently of any upstream gateway credentials."""

    def __init__(self, app: ASGIApp, token: str):
        self.app = app
        self.expected = token.encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope["method"] == "GET" and scope["path"] in {"/", "/healthz"}:
            await self.app(scope, receive, send)
            return
        if scope["method"] in {"GET", "HEAD"} and DOWNLOAD_PATH.fullmatch(scope["path"]):
            # The route validates a temporary, single-file capability instead of the main key.
            await self.app(scope, receive, send)
            return
        if scope["method"] == "PUT" and UPLOAD_PATH.fullmatch(scope["path"]):
            await self.app(scope, receive, send)
            return
        sandbox_headers = [v for k, v in scope["headers"] if k.lower() == b"x-sandbox-token"]
        authenticated = len(sandbox_headers) == 1 and hmac.compare_digest(
            sandbox_headers[0], self.expected
        )
        if not authenticated:
            response = JSONResponse(
                {"error": "unauthorized", "message": "Provide a valid X-Sandbox-Token"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


@dataclass
class Services:
    settings: Settings
    boot_id: str
    workspaces: Workspaces
    jobs: Jobs
    files: Files
    exports: Exports
    uploads: Uploads


def create_app(settings: Settings | None = None):
    settings = settings or Settings.from_env()
    boot_id = uuid.uuid4().hex[:16]
    workspaces = Workspaces(settings)
    jobs = Jobs(settings, workspaces, boot_id)
    files = Files(workspaces)
    exports = Exports(workspaces)
    uploads = Uploads(workspaces)
    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=list(settings.allowed_hosts),
        allowed_origins=list(settings.allowed_origins),
    )
    upload_security = TransportSecurityMiddleware(transport_security)

    @asynccontextmanager
    async def lifespan(_server: MCPServer):
        await exports.start()
        try:
            await uploads.start()
            try:
                yield
            finally:
                try:
                    await jobs.shutdown()
                finally:
                    await uploads.close()
        finally:
            await exports.close()

    mcp = MCPServer(
        "Runlet",
        version=APP_VERSION,
        lifespan=lifespan,
        subscriptions=False,
        instructions=(
            "Shared execution environment for trusted agents. Use separate workspaces for "
            "independent tasks. Git commits, pushes and branch changes are your responsibility. "
            "No automatic checkpoints. Store repo URL and recovery ref outside this server. "
            "After a restart, recreate missing workspaces with that repo/ref. "
            "Jobs and file tools can run concurrently within a workspace. Native writes/edits "
            "to the same resolved file queue in order. Coordinate shell commands that touch "
            "the same files, Git checkout or dependency environment yourself. "
            "Shell jobs share global and per-workspace concurrency limits. "
            "Workspace deletion requires all active operations to finish. "
            "Use exec tty=true for a terminal, job_write_stdin for input, job_resize for size, "
            "image_read for screenshots, and audio_read for audio clips. "
            "Use file_export for temporary download links to finished files; links grant access "
            "to one snapshot until expiry or server restart. "
            "Use file_upload to create a single-file upload ticket, then have the harness "
            "stream raw bytes to its upload_url with HTTP PUT. File bytes stay outside MCP. "
            "Waits default to completion; use wait_for=output for interactive log batches "
            "and wait_seconds=0 for immediate snapshots. Read with next_cursor. "
            "Jobs continue across client disconnects, but not server restarts."
        ),
    )

    @mcp.custom_route("/", methods=["GET"])
    async def index(request: Request):
        return JSONResponse(
            {
                "name": "Runlet",
                "mcp_endpoint": "/mcp",
                "authentication": "X-Sandbox-Token: <SANDBOX_TOKEN>",
            }
        )

    @mcp.custom_route("/healthz", methods=["GET"])
    async def health(request: Request):
        return JSONResponse({"status": "ok"})

    @mcp.custom_route("/downloads/{token}", methods=["GET", "HEAD"])
    async def download(request: Request):
        return exports.response(request.path_params["token"])

    @mcp.custom_route("/uploads/{token}", methods=["PUT"])
    async def upload(request: Request):
        if error := await upload_security.validate_request(request):
            return error
        return await uploads.receive(request.path_params["token"], request)

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def server_info() -> JsonResult:
        """Inspect the server boot ID and limits. A new boot ID means previous jobs are gone."""
        data = {
            "boot_id": boot_id,
            "server_version": APP_VERSION,
            "mcp_sdk_version": MCP_VERSION,
            "max_concurrent_jobs": settings.max_jobs,
            "max_concurrent_jobs_per_workspace": settings.max_concurrent_jobs_per_workspace,
            "default_timeout": settings.default_timeout,
            "max_timeout": settings.max_timeout,
            "output_buffer_bytes": settings.max_output_bytes,
            "response_bytes": settings.response_bytes,
            "max_file_bytes": settings.max_file_bytes,
            "exports": {
                "enabled": bool(settings.public_base_url),
                "ttl_seconds": settings.export_ttl_seconds,
                "max_file_bytes": settings.max_export_bytes,
                "max_exports": settings.max_exports,
            },
            "uploads": {
                "enabled": bool(settings.public_base_url),
                "ttl_seconds": settings.upload_ttl_seconds,
                "max_file_bytes": settings.max_upload_bytes,
                "max_uploads": settings.max_uploads,
                "timeout_seconds": settings.upload_timeout,
            },
            "waiting": {
                "exec": {"default_seconds": 2, "max_seconds": MAX_ACTION_WAIT_SECONDS},
                "job_status": {
                    "default_seconds": DEFAULT_STATUS_WAIT_SECONDS,
                    "max_seconds": settings.max_job_status_wait_seconds,
                },
                "job_write_stdin": {"default_seconds": 0, "max_seconds": MAX_ACTION_WAIT_SECONDS},
                "output_batch_ms": int(OUTPUT_BATCH_SECONDS * 1000),
            },
            "interactive": {
                "pty": True,
                "stdin": True,
                "resize": True,
                "max_stdin_bytes": MAX_STDIN_BYTES,
            },
            "audio": {
                "mime_type": "audio/wav",
                "sample_rate_hz": audio.SAMPLE_RATE,
                "channels": 1,
                "max_duration_seconds": audio.MAX_DURATION,
                "max_concurrent_reads": audio.MAX_CONCURRENT_READS,
            },
            "images": {
                "formats": ["PNG", "JPEG", "WebP", "GIF"],
                "max_input_bytes": MAX_IMAGE_BYTES,
                "max_pixels": MAX_IMAGE_PIXELS,
                "max_output_bytes": MAX_IMAGE_OUTPUT_BYTES,
                "default_max_dimension": DEFAULT_IMAGE_DIMENSION,
                "max_dimension": MAX_IMAGE_DIMENSION,
                "max_concurrent_reads": MAX_CONCURRENT_IMAGES,
            },
            "concurrency": {
                "parallel_jobs_per_workspace": True,
                "file_mutations": "queued_per_resolved_path",
                "workspace_deletion": "idle_only",
            },
            "persistence": "Persist SANDBOX_ROOT or explicitly push Git state to recover files",
        }
        return _json_result(data)

    @mcp.tool()
    async def workspace_create(
        repo_url: str | None = None,
        ref: str | None = None,
        workspace_id: str | None = None,
    ) -> JsonResult:
        """Create a scratch workspace or clone GitHub HTTPS repo/ref. Reuse existing IDs unchanged.

        Omit all arguments for a new scratch workspace. A supplied ID that is missing requires
        repo_url to avoid silently replacing lost work with an empty workspace. Keep the ID,
        repo_url and desired recovery ref outside this server. Dependencies get a fresh Python venv.
        """
        return _json_result(
            {**await workspaces.create(repo_url, ref, workspace_id), "boot_id": boot_id}
        )

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def workspace_list() -> JsonResult:
        """List local workspaces, checkout state, busy flags and active job counts."""
        return _json_result({"boot_id": boot_id, "workspaces": await workspaces.list()})

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def workspace_get(workspace_id: str) -> JsonResult:
        """Inspect an existing workspace and its retained job IDs without changing its checkout."""
        data = {
            **await workspaces.info(workspace_id),
            "boot_id": boot_id,
            "jobs": [
                {"job_id": job.job_id, "state": job.state}
                for job in jobs.items.values()
                if job.workspace_id == workspace_id
            ],
        }
        return _json_result(data)

    @mcp.tool(annotations=ToolAnnotations(destructive_hint=True))
    async def workspace_delete(workspace_id: str) -> JsonResult:
        """Delete local files, including unpushed work. Reject active jobs or file operations."""
        result = await workspaces.delete(workspace_id)
        jobs.forget_workspace(workspace_id)
        uploads.forget_workspace(workspace_id)
        return _json_result(result)

    @mcp.tool(name="exec", annotations=ToolAnnotations(destructive_hint=True))
    async def execute(
        workspace_id: str,
        command: str,
        cwd: str = ".",
        env: dict[str, str] | None = None,
        timeout: float | None = None,
        wait_seconds: float = 2,
        wait_for: WaitFor = "completion",
        request_id: str | None = None,
        tty: bool = False,
        rows: int = 24,
        cols: int = 80,
        max_output_bytes: int | None = None,
    ) -> JsonResult:
        """Run Bash in a workspace. Short commands return results; long commands return a job ID.

        wait_for defaults to completion: log writes do not end the wait. Choose output
        for interactive commands; bytes batch for up to 200 ms, with immediate return on
        job exit or a full response. wait_seconds=0 returns immediately. A wait deadline
        leaves the job running. Wait up to 20 seconds here or use job_status for longer waits.
        max_output_bytes limits this page to 1..server_info.response_bytes raw output bytes.
        timeout separately limits job execution.
        Each command starts a fresh shell with workspace-local HOME, TMPDIR and Python venv.
        cwd is relative. stdout/stderr are merged, buffered and bounded. Jobs survive a client
        disconnect; poll job_status with next_cursor for new output. All descendants are stopped
        when the job ends. Reusing request_id deduplicates only while its record is retained in
        this server boot. Check server_info after connection loss; never blindly replay a job
        after restart. Git operations happen only when you explicitly run them.
        New jobs require capacity in both the workspace and global job limits. A full
        workspace returns workspace_concurrency_limit; a full server returns server_busy.
        Multiple jobs and file tools may run in the same workspace at once. Coordinate commands
        that change the same files, Git checkout, or dependency environment yourself.
        stdin is open for every job. Use job_write_stdin to send input or close a pipe's stdin.
        tty=true allocates a controlling terminal; rows/cols set its initial size. Terminal output
        includes echo, ANSI sequences and CRLF. Job timeout still applies while waiting for input.
        """
        data = await jobs.start(
            workspace_id,
            command,
            cwd=cwd,
            env=env,
            timeout=timeout,
            wait_seconds=wait_seconds,
            wait_for=wait_for,
            request_id=request_id,
            tty=tty,
            rows=rows,
            cols=cols,
            max_output_bytes=max_output_bytes,
        )
        return _json_result(data)

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def job_status(
        job_id: str,
        cursor: int = 0,
        wait_seconds: float = DEFAULT_STATUS_WAIT_SECONDS,
        wait_for: WaitFor = "completion",
        max_output_bytes: int | None = None,
    ) -> JsonResult:
        """Wait for completion or batched output, then read from the byte cursor.

        Completion mode ignores log writes and returns at job exit or the wait deadline.
        Output mode batches bytes for at most 200 ms after the first observed output;
        a full response or job exit returns immediately. wait_seconds=0 reads immediately.
        See server_info.waiting.job_status.max_seconds for the wait limit. Waiting never
        cancels a job. max_output_bytes caps this page at 1..server_info.response_bytes.
        Drain has_more with next_cursor and wait_seconds=0. Check truncated for lost bytes.
        """
        return _json_result(
            await jobs.status(job_id, cursor, wait_seconds, wait_for, max_output_bytes)
        )

    @mcp.tool(annotations=ToolAnnotations(destructive_hint=True))
    async def job_cancel(job_id: str) -> JsonResult:
        """Stop a job and its descendants. File edits and external side effects remain."""
        return _json_result(await jobs.cancel(job_id))

    @mcp.tool(annotations=ToolAnnotations(destructive_hint=True))
    async def job_write_stdin(
        job_id: str,
        chars: str = "",
        close_stdin: bool = False,
        expected_input_offset: int | None = None,
        cursor: int = 0,
        wait_seconds: float = 0,
        max_output_bytes: int | None = None,
    ) -> JsonResult:
        """Send up to 64 KiB of UTF-8 to a running pipe or terminal job, then read output.

        Sends chars exactly; include a newline to submit a terminal line. Control characters
        such as Ctrl-C (\\u0003) and Ctrl-D (\\u0004) are supported in terminals. close_stdin sends
        real EOF for pipe jobs; PTYs cannot half-close, so send Ctrl-D or cancel instead.
        Input calls queue per job. expected_input_offset rejects stale/replayed writes; input_offset
        counts bytes accepted for delivery, not consumption by the application. Inspect job_status
        after an interrupted call before retrying. cursor follows job_status; positive
        wait_seconds waits for batched output or job exit, up to 20 seconds.
        max_output_bytes caps returned output as in job_status and does not limit input.
        """
        data = await jobs.write_stdin(
            job_id,
            chars,
            close_stdin,
            expected_input_offset,
            cursor,
            wait_seconds,
            max_output_bytes,
        )
        return _json_result(data)

    @mcp.tool(annotations=ToolAnnotations(destructive_hint=False))
    async def job_resize(job_id: str, rows: int, cols: int) -> JsonResult:
        """Resize a running PTY to 1–1000 rows/columns and notify its foreground process."""
        return _json_result(await jobs.resize(job_id, rows, cols))

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True), structured_output=False)
    async def image_read(
        workspace_id: str, path: str, max_dimension: int = DEFAULT_IMAGE_DIMENSION
    ) -> list[TextContent | ImageContent]:
        """Return a validated PNG/JPEG/WebP/GIF as native MCP image content plus metadata.

        Paths stay inside the workspace. Input limits are 10 MiB and 25 megapixels. Previews fit
        max_dimension (default 1600, maximum 4096), and may shrink further to stay under 2 MiB.
        EXIF orientation is applied and metadata stripped. Animated files show their first frame.
        """
        image = await files.image(workspace_id, path, max_dimension)
        return [
            TextContent(type="text", text=json.dumps(image.metadata)),
            ImageContent(
                type="image", data=base64.b64encode(image.data).decode(), mime_type=image.mime_type
            ),
        ]

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True), structured_output=False)
    async def audio_read(
        workspace_id: str,
        path: str,
        start_seconds: float = 0,
        duration_seconds: float = audio.MAX_DURATION,
    ) -> list[TextContent | AudioContent]:
        """Listen to the first audio track of a workspace audio or video file.

        Returns metadata and native 24 kHz mono WAV audio. Request up to 24 seconds
        (default 24). Advance start_seconds to inspect another interval.
        """
        data, duration = await files.audio(workspace_id, path, start_seconds, duration_seconds)
        metadata = {
            "path": path,
            "start_seconds": start_seconds,
            "duration_seconds": duration,
            "sample_rate_hz": audio.SAMPLE_RATE,
            "channels": 1,
            "bytes": len(data),
        }
        return [
            TextContent(type="text", text=json.dumps(metadata)),
            AudioContent(type="audio", data=base64.b64encode(data).decode(), mime_type="audio/wav"),
        ]

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
    async def file_export(workspace_id: str, path: str) -> JsonResult:
        """Snapshot one workspace file and return metadata plus an expiring download URL.

        Requires PUBLIC_BASE_URL. Anyone holding the URL can download this single snapshot
        without X-Sandbox-Token until expiry or server restart. The snapshot survives edits
        and workspace deletion. Native file writes/edits queue with the snapshot copy; stop
        shell writers before exporting. Use shell tools to ZIP directories first.
        """
        return _json_result(await exports.create(workspace_id, path))

    @mcp.tool(annotations=ToolAnnotations(destructive_hint=True))
    async def file_upload(
        workspace_id: str,
        path: str,
        size_bytes: int,
        sha256: str,
        overwrite: bool = False,
    ) -> JsonResult:
        """Create an expiring single-use ticket for streaming one file into a workspace.

        Requires PUBLIC_BASE_URL. The harness sends raw bytes to upload_url with HTTP PUT;
        no file bytes belong in this tool call. Bind the exact byte count and SHA-256 first.
        The URL authorizes only that destination without X-Sandbox-Token. A PUT attempt
        consumes it; obtain a new ticket after failure. Verified uploads publish atomically
        through the native file queue. Existing files require overwrite=true. Tickets expire
        on workspace deletion or server restart. Gateway authentication still applies.
        """
        return _json_result(uploads.create(workspace_id, path, size_bytes, sha256, overwrite))

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def file_read(
        workspace_id: str,
        path: str,
        offset: int = 0,
        max_bytes: int = 65_536,
        encoding: Literal["utf-8", "base64"] = "utf-8",
    ) -> JsonResult:
        """Read a bounded relative file chunk. Use base64 for exact binary or UTF-8 chunks."""
        return _json_result(await files.read(workspace_id, path, offset, max_bytes, encoding))

    @mcp.tool(annotations=ToolAnnotations(destructive_hint=True))
    async def file_write(
        workspace_id: str,
        path: str,
        content: str,
        encoding: Literal["utf-8", "base64"] = "utf-8",
    ) -> JsonResult:
        """Atomically create/replace a file. Writes to the same resolved path queue.

        Different files run in parallel, alongside shell jobs. Shell commands do not participate
        in native file locks.
        """
        return _json_result(await files.write(workspace_id, path, content, encoding))

    @mcp.tool(annotations=ToolAnnotations(destructive_hint=True))
    async def file_edit(
        workspace_id: str,
        path: str,
        old_text: str,
        new_text: str,
        replace_all: bool = False,
    ) -> JsonResult:
        """Edit an existing UTF-8 file by exact text replacement, without rewriting it in the call.

        old_text must match exactly one location unless replace_all=true. Include surrounding
        context to distinguish repeated text. Missing or ambiguous matches leave the file unchanged.
        Native edits/writes to the same resolved path queue; different files run in parallel,
        including while shell jobs run. Shell commands do not participate in native file locks.
        Writes are atomic and preserve permissions/newlines. Both the current file and edited
        result must fit MAX_FILE_BYTES. No shell or Git command is run.
        """
        return _json_result(await files.edit(workspace_id, path, old_text, new_text, replace_all))

    app = mcp.streamable_http_app(
        stateless_http=True,
        json_response=True,
        max_request_body_size=4 * 1024 * 1024,
        transport_security=transport_security,
    )
    app.state.services = Services(settings, boot_id, workspaces, jobs, files, exports, uploads)
    app.add_middleware(SandboxTokenMiddleware, token=settings.token)
    return app


def main() -> None:
    # Access-log request paths would disclose temporary transfer capabilities.
    uvicorn.run(
        create_app(),
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8000")),
        workers=1,
        access_log=False,
    )


if __name__ == "__main__":
    main()
