import asyncio
import json
import os
import re
import shutil
import tempfile
import uuid
from pathlib import Path

from app.core.config import settings

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


async def _run_cmd(*args: str) -> tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    return proc.returncode or 0, stdout, stderr


async def _probe_media_info(path: Path) -> tuple[str, list[str], float]:
    """Return (format_name, audio_codecs, duration_sec) using ffprobe."""
    code, stdout, _stderr = await _run_cmd(
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=format_name,duration",
        "-show_entries",
        "stream=codec_type,codec_name,duration",
        "-of",
        "json",
        str(path),
    )
    if code != 0 or not stdout:
        return "", [], 0.0

    try:
        info = json.loads(stdout.decode("utf-8"))
    except json.JSONDecodeError:
        return "", [], 0.0

    fmt = info.get("format") or {}
    format_name = str(fmt.get("format_name") or "").lower()

    duration_sec = 0.0
    raw_dur = fmt.get("duration")
    if raw_dur not in (None, "", "N/A"):
        try:
            duration_sec = max(0.0, float(raw_dur))
        except (TypeError, ValueError):
            duration_sec = 0.0

    audio_codecs: list[str] = []
    for stream in info.get("streams") or []:
        if stream.get("codec_type") == "audio":
            codec = str(stream.get("codec_name") or "").lower()
            if codec:
                audio_codecs.append(codec)
            if duration_sec == 0.0:
                s_dur = stream.get("duration")
                if s_dur not in (None, "", "N/A"):
                    try:
                        duration_sec = max(0.0, float(s_dur))
                    except (TypeError, ValueError):
                        pass

    return format_name, audio_codecs, duration_sec


class LocalStorageProvider:
    """File storage provider rooted at settings.storage_dir (/app/data)."""

    def __init__(self, base_dir: str | Path | None = None) -> None:
        self.base_dir = Path(base_dir or settings.storage_dir).resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def resolve_path(self, relative_path: str) -> Path:
        candidate = (self.base_dir / relative_path).resolve()
        if self.base_dir not in candidate.parents and candidate != self.base_dir:
            raise ValueError("Invalid storage path traversal attempt")
        return candidate

    def save_resume(
        self,
        user_id: uuid.UUID,
        resume_id: uuid.UUID,
        filename: str,
        content: bytes,
    ) -> str:
        safe_name = _SAFE_NAME_RE.sub("_", Path(filename).name).strip("._") or "resume"
        rel_path = f"resumes/{user_id}/{resume_id}_{safe_name}"
        abs_path = self.resolve_path(rel_path)
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        abs_path.write_bytes(content)
        return rel_path

    async def save_turn_audio(
        self,
        session_id: uuid.UUID | str,
        turn_index: int,
        raw_bytes: bytes,
        filename: str | None = None,
    ) -> tuple[str, float]:
        """Remux/transcode uploaded turn audio to disk-seekable WebM/Opus and probe duration."""
        if not raw_bytes:
            raise ValueError("Uploaded audio payload is empty.")

        rel_path = f"sessions/{session_id}/turn_{turn_index}.webm"
        dest_path = self.resolve_path(rel_path)
        dest_path.parent.mkdir(parents=True, exist_ok=True)

        raw_suffix = Path(filename or "").suffix.lower()
        if not raw_suffix or len(raw_suffix) > 10 or not raw_suffix.startswith("."):
            raw_suffix = ".bin"

        raw_fd, raw_tmp_str = tempfile.mkstemp(
            prefix=f"raw_turn_{turn_index}_",
            suffix=raw_suffix,
            dir=dest_path.parent,
        )
        raw_tmp_path = Path(raw_tmp_str)
        fixed_tmp_path = dest_path.with_name(
            f".fixed_turn_{turn_index}_{uuid.uuid4().hex[:8]}.webm"
        )

        try:
            with os.fdopen(raw_fd, "wb") as handle:
                handle.write(raw_bytes)

            format_name, audio_codecs, _ = await _probe_media_info(raw_tmp_path)
            is_webm_opus = "webm" in format_name and "opus" in audio_codecs

            remux_ok = False
            if is_webm_opus:
                code, _out, _err = await _run_cmd(
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(raw_tmp_path),
                    "-c",
                    "copy",
                    "-cues_to_front",
                    "1",
                    str(fixed_tmp_path),
                )
                remux_ok = (
                    code == 0
                    and fixed_tmp_path.exists()
                    and fixed_tmp_path.stat().st_size > 0
                )

            if not remux_ok:
                code, _out, err = await _run_cmd(
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(raw_tmp_path),
                    "-vn",
                    "-c:a",
                    "libopus",
                    "-cues_to_front",
                    "1",
                    str(fixed_tmp_path),
                )
                if code != 0 or not fixed_tmp_path.exists():
                    err_text = err.decode("utf-8", errors="replace").strip()
                    raise RuntimeError(f"ffmpeg failed to normalize turn audio: {err_text}")

            _, _, duration_sec = await _probe_media_info(fixed_tmp_path)
            os.replace(fixed_tmp_path, dest_path)
            return rel_path, round(duration_sec, 3)
        finally:
            raw_tmp_path.unlink(missing_ok=True)
            fixed_tmp_path.unlink(missing_ok=True)

    def read_file(self, relative_path: str) -> bytes:
        return self.resolve_path(relative_path).read_bytes()

    def delete_file(self, relative_path: str) -> None:
        try:
            abs_path = self.resolve_path(relative_path)
        except ValueError:
            return
        abs_path.unlink(missing_ok=True)

    def delete_session_dir(self, session_id: uuid.UUID | str) -> None:
        session_rel = f"sessions/{session_id}"
        try:
            abs_dir = self.resolve_path(session_rel)
        except ValueError:
            return
        if abs_dir.exists():
            shutil.rmtree(abs_dir, ignore_errors=True)


storage_provider = LocalStorageProvider()
