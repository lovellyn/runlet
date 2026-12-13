"""Short, seekable audio previews for MCP clients."""

import io
import math
import subprocess
import wave
from pathlib import Path

from .errors import SandboxError

SAMPLE_RATE = 24_000
MAX_DURATION = 24
MAX_CONCURRENT_READS = 2
# Accept self-contained media only. Exclude playlists and nested input formats.
INPUT_FORMATS = (
    "wav,mp3,flac,ogg,aac,aiff,opus,mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpeg,mpegts,asf"
)


def preview(path: Path, start: float, duration: float) -> tuple[bytes, float]:
    if not math.isfinite(start) or start < 0 or not 1 / SAMPLE_RATE <= duration <= MAX_DURATION:
        raise SandboxError(
            "invalid_range", "Use a nonnegative start and a duration of one sample to 24 seconds"
        )

    # Seek before decoding. Raw PCM lets us write an accurate WAV header even at EOF.
    # fmt: off
    command = [
        "ffmpeg", "-nostdin", "-v", "error",
        "-protocol_whitelist", "file", "-format_whitelist", INPUT_FORMATS,
        "-threads", "1", "-ss", f"{start:.6f}", "-i", str(path),
        "-map", "0:a:0", "-t", f"{duration:.6f}", "-ac", "1", "-ar", str(SAMPLE_RATE),
        "-f", "s16le", "-fs", str(MAX_DURATION * SAMPLE_RATE * 2), "pipe:1",
    ]
    # fmt: on
    try:
        pcm = subprocess.run(
            command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15, check=True
        ).stdout
    except FileNotFoundError as error:
        raise SandboxError("ffmpeg_unavailable", "Install FFmpeg to read audio") from error
    except subprocess.TimeoutExpired as error:
        raise SandboxError("audio_timeout", "Audio decoding exceeded 15 seconds") from error
    except subprocess.CalledProcessError as error:
        raise SandboxError(
            "invalid_audio", "Cannot decode an audio track from this file"
        ) from error

    pcm = pcm[: round(duration * SAMPLE_RATE) * 2]
    if not pcm:
        raise SandboxError("empty_audio", "No audio samples in the requested interval")
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "NONE"))
        wav.writeframes(pcm)
    return output.getvalue(), len(pcm) / (2 * SAMPLE_RATE)
