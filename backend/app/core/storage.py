import re
import shutil
import uuid
from pathlib import Path

from app.core.config import settings

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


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
