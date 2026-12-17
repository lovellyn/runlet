# Changelog

## 0.8.0 — 2026-12-18

- Return successful JSON results only in `structuredContent`. Clients that read
  the JSON text copy from `content` must switch to `structuredContent`.
  Errors and native image and audio results still use `content`.

## 0.7.0 — 2026-12-14

- Allow job_status to wait up to MAX_JOB_STATUS_WAIT_SECONDS (default 300).
  Keep exec and job_write_stdin capped at 20 seconds.
- Replace the flat server_info.waiting fields with per-tool defaults and limits
  and a shared output_batch_ms.
- Add max_output_bytes to exec, job_status and job_write_stdin for smaller
  output pages without changing retained logs.

## 0.6.0 — 2026-12-13

- Add audio_read for native MCP audio previews from workspace audio and video files.

## 0.5.2 — 2026-12-02

- Batch streamed upload writes into at most 1 MiB of staging memory per upload.
  Write large incoming chunks directly. Check byte count and SHA-256 before
  atomically publishing the verified file.
- Retain 256 KiB download response chunks and return the examples to their
  pre-0.5.1 scope.

## 0.5.1 — 2026-12-02

- Increase download response chunks and harness upload reads to 256 KiB.
- Reuse a dedicated HTTP client across uploads and downloads.
- Add a download client that resumes interrupted transfers and verifies each
  file before publishing it atomically.

## 0.5.0 — 2026-11-17

- Add explicit completion/output wait modes to exec and job_status. Both default
  to completion; job_status now waits up to 20 seconds by default. Immediate
  snapshots use wait_seconds=0.
- Batch output in a fixed 200 ms window that cannot outlive the request deadline.
  Full responses and terminal jobs return immediately. Positive stdin waits use
  output mode, including prompts without a newline.
- Preserve independent job lifetime, cursor pagination, truncation reporting, and
  cancellation behavior. Advertise wait capabilities in server_info.
- Add the reusable follow_job harness iterator, detailed waiting documentation,
  and regression/container coverage.

## 0.4.2 — 2026-11-03

- Default to 10 concurrent jobs globally and 4 per workspace, with matching
  environment examples and deployment documentation.

- Clarify that the per-workspace cap applies to concurrent jobs: use
  MAX_CONCURRENT_JOBS_PER_WORKSPACE and report
  max_concurrent_jobs_per_workspace in server_info.
- Use workspace_concurrency_limit for a full workspace. Job history remains
  independently bounded by MAX_JOB_RECORDS.

## 0.4.1 — 2026-11-03

- Add MAX_JOBS_PER_WORKSPACE (default 4) alongside the existing global job limit.
  New jobs return workspace_job_limit when their workspace is full; other
  workspaces can still use remaining global capacity.
- Report both limits through server_info and preserve request-id retries without
  admitting duplicate jobs. Reuse the existing job counters and cleanup paths.
- Add concurrent admission, lifecycle, MCP, and container regression coverage.

## 0.4.0 — 2026-11-03

- Add file_upload tickets and raw HTTP PUT transfers with bounded-memory streaming,
  exact byte-count and SHA-256 verification, and atomic publication.
- Scope single-use upload capabilities to one workspace, destination, and overwrite
  policy; enforce host/origin checks, size/concurrency limits, expiry, and timeouts.
- Clean partial uploads after disconnects, cancellation, shutdown, and restart;
  coordinate publication with native file edits and active workspace deletion.
- Add a reusable streaming harness client, upload documentation, regression tests,
  and a container smoke check above the MCP request-body limit.

## 0.3.3 — 2026-10-26

- Expose expected Runlet error codes and explanations through MCP using the SDK's
  ToolError type, while keeping unexpected internal exceptions masked.
- Add MCP transport regression tests and container checks for error reporting.

## 0.3.2 — 2026-10-26

- Include GitHub CLI from its official signed APT repository, retain its license,
  and verify it in container smoke tests. Reuse GITHUB_TOKEN for agent commands.
- Default deployment examples to latest and remove per-release image-reference edits.

## 0.3.1 — 2026-10-26

- Upgrade Pillow to 13.0.0 for upstream security fixes and restrict preview decoder formats.
- Reject file paths supplied as clone refs instead of silently using the default branch.
- Reject empty workspace IDs and nonfinite timeout settings before setup begins.
- Retain Node's upstream license and third-party notices in the container image.
- Validate stable release tags before dependency installation and container builds.
- Streamline release and deployment instructions and document download-client identification.

## 0.3.0

- Name the project Runlet, with the runlet Python package, CLI, and container examples.
- Prepare a general-purpose Linux MCP server repository under the Apache License 2.0.
- Make Docker and source deployment independent of any hosting provider.
- Use port 8000 by default and /data for container workspace persistence.
- Configure public hosts and origins explicitly.
- Group monthly Dependabot version updates per ecosystem and limit each to one open PR.
- Retry connection resets and premature HTTP disconnects during container startup checks.
- Resolve Docker's current published port again after restarting the smoke-test container.
- Add bounded file snapshots with expiring download capabilities, streaming,
  HEAD/range support, checksums, and automatic cache cleanup.
- Add Python/package CI, Docker smoke validation, and stable-release GHCR publishing.
- Add a small Hugging Face deployment example that consumes the published image.
- Keep user/group setup in deployment wrappers; the shared image inherits
  Ubuntu's default root user.
- Retain MCP SDK 2.x, parallel jobs and file tools, PTY/stdin/resize, native image
  previews, detached-child cleanup, and the existing development toolchain.
