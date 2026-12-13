import pytest

from runlet.config import Settings


@pytest.mark.parametrize(
    "variable", ["DEFAULT_JOB_TIMEOUT", "MAX_JOB_TIMEOUT", "SETUP_TIMEOUT", "UPLOAD_TIMEOUT"]
)
@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
def test_timeouts_reject_nonfinite_environment_values(monkeypatch, variable, value):
    monkeypatch.setenv("SANDBOX_TOKEN", "example")
    monkeypatch.setenv(variable, value)
    with pytest.raises(ValueError, match="finite and positive"):
        Settings.from_env()


@pytest.mark.parametrize(
    "url",
    [
        "ftp://files.example.com",
        "https://user:pass@files.example.com",
        "https://files.example.com/?token=x",
        "https://files.example.com/#x",
        "https://files.example.com/?",
        "https://files.example.com/#",
        "https://files.example.com/\\path",
        "https://files.example.com/with space",
        "https://",
    ],
)
def test_public_base_url_rejects_invalid_values(url):
    with pytest.raises(ValueError, match="PUBLIC_BASE_URL"):
        Settings(token="example", public_base_url=url)


def test_export_settings_from_environment(monkeypatch):
    monkeypatch.setenv("SANDBOX_TOKEN", "example")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://files.example.com")
    monkeypatch.setenv("EXPORT_TTL_SECONDS", "60")
    monkeypatch.setenv("MAX_EXPORT_BYTES", "1024")
    monkeypatch.setenv("MAX_EXPORTS", "2")
    settings = Settings.from_env()
    assert (settings.export_ttl_seconds, settings.max_export_bytes, settings.max_exports) == (
        60,
        1024,
        2,
    )
    assert settings.public_base_url == "https://files.example.com"


def test_public_hosts_and_origins_require_explicit_configuration(monkeypatch):
    monkeypatch.setenv("SANDBOX_TOKEN", "test-token")
    monkeypatch.setenv("SPACE_HOST", "implicit-provider.example")
    monkeypatch.delenv("ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("ALLOWED_ORIGINS", raising=False)
    settings = Settings.from_env()
    assert "implicit-provider.example" not in settings.allowed_hosts
    assert "https://implicit-provider.example" not in settings.allowed_origins
    monkeypatch.setenv("ALLOWED_HOSTS", " sandbox.example.com, sandbox.example.com:8443 ")
    monkeypatch.setenv("ALLOWED_ORIGINS", " https://sandbox.example.com ")
    configured = Settings.from_env()
    assert set(settings.allowed_hosts) < set(configured.allowed_hosts)
    assert "sandbox.example.com:8443" in configured.allowed_hosts
    assert "https://sandbox.example.com" in configured.allowed_origins


def test_upload_settings_from_environment(monkeypatch):
    monkeypatch.setenv("SANDBOX_TOKEN", "example")
    for key, value in {
        "UPLOAD_TTL_SECONDS": "60",
        "MAX_UPLOAD_BYTES": "1024",
        "MAX_UPLOADS": "3",
        "UPLOAD_TIMEOUT": "12.5",
    }.items():
        monkeypatch.setenv(key, value)
    settings = Settings.from_env()
    assert (
        settings.upload_ttl_seconds,
        settings.max_upload_bytes,
        settings.max_uploads,
        settings.upload_timeout,
    ) == (60, 1024, 3, 12.5)


def test_job_limits_from_environment(monkeypatch):
    monkeypatch.setenv("SANDBOX_TOKEN", "example")
    monkeypatch.setenv("MAX_CONCURRENT_JOBS", "10")
    monkeypatch.setenv("MAX_CONCURRENT_JOBS_PER_WORKSPACE", "4")
    configured = Settings.from_env()
    assert configured.max_jobs == 10 and configured.max_concurrent_jobs_per_workspace == 4


@pytest.mark.parametrize("value", ["0", "-1"])
def test_workspace_concurrency_limit_must_be_positive(monkeypatch, value):
    monkeypatch.setenv("SANDBOX_TOKEN", "example")
    monkeypatch.setenv("MAX_CONCURRENT_JOBS_PER_WORKSPACE", value)
    with pytest.raises(ValueError, match="max_concurrent_jobs_per_workspace"):
        Settings.from_env()


def test_default_concurrent_job_limits(monkeypatch):
    monkeypatch.setenv("SANDBOX_TOKEN", "example")
    monkeypatch.delenv("MAX_CONCURRENT_JOBS", raising=False)
    monkeypatch.delenv("MAX_CONCURRENT_JOBS_PER_WORKSPACE", raising=False)
    for configured in (Settings.from_env(), Settings(token="example")):
        assert configured.max_jobs == 10
        assert configured.max_concurrent_jobs_per_workspace == 4


def test_status_wait_limit(monkeypatch):
    monkeypatch.setenv("SANDBOX_TOKEN", "test-token")
    monkeypatch.setenv("MAX_JOB_STATUS_WAIT_SECONDS", "90")
    assert Settings.from_env().max_job_status_wait_seconds == 90
    monkeypatch.setenv("MAX_JOB_STATUS_WAIT_SECONDS", "19")
    with pytest.raises(ValueError, match="MAX_JOB_STATUS_WAIT_SECONDS"):
        Settings.from_env()
