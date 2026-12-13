import io
import subprocess
import wave

import pytest

from runlet.audio import preview
from runlet.errors import SandboxError


@pytest.mark.parametrize(
    "start,duration", [(-1, 1), (float("inf"), 1), (0, 0), (0, 24.01), (0, float("nan"))]
)
def test_invalid_interval(tmp_path, start, duration):
    with pytest.raises(SandboxError, match="invalid_range"):
        preview(tmp_path / "unused", start, duration)


def test_seek_and_short_final_clip(tmp_path):
    path = tmp_path / "sample.wav"
    with wave.open(str(path), "wb") as source:
        source.setparams((1, 2, 24000, 0, "NONE", "NONE"))
        source.writeframes(b"\x00\x00" * 12000 + b"\x10\x20" * 6000)
    data, duration = preview(path, 0.5, 24)
    assert duration == 0.25
    with wave.open(io.BytesIO(data)) as clip:
        assert clip.readframes(6000) == b"\x10\x20" * 6000
    with pytest.raises(SandboxError, match="empty_audio"):
        preview(path, 1, 1)


def test_video_audio_and_missing_track(tmp_path):
    path = tmp_path / "video with spaces.mp4"
    for audio in (False, True):
        inputs = ["-f", "lavfi", "-i", "sine=duration=1"] if audio else []
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=size=32x32:duration=1",
                *inputs,
                "-c:v",
                "mpeg4",
                str(path),
            ],
            check=True,
        )
        if audio:
            data, duration = preview(path, 0.25, 0.5)
            assert duration == 0.5
            with wave.open(io.BytesIO(data)) as clip:
                assert any(clip.readframes(12000))
        else:
            with pytest.raises(SandboxError, match="invalid_audio"):
                preview(path, 0, 1)


def test_invalid_media(tmp_path):
    path = tmp_path / "bad.mp3"
    path.write_bytes(b"not audio")
    with pytest.raises(SandboxError, match="invalid_audio"):
        preview(path, 0, 1)


async def test_workspace_paths(sandbox):
    workspaces, _, files = sandbox
    workspace_id = (await workspaces.create())["workspace_id"]
    for path, code in [("../outside", "invalid_path"), ("missing.wav", "file_not_found")]:
        with pytest.raises(SandboxError, match=code):
            await files.audio(workspace_id, path, 0, 1)
