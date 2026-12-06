"""Owner-only local token files. The token is never returned to callers."""

from __future__ import annotations

import os
from pathlib import Path


class TokenStore:
    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory)

    def path_for(self, machine_id: str) -> Path:
        return self.directory / f"{machine_id}.env"

    def write(self, machine_id: str, token: str, model_id: str) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.directory, 0o700)
        except OSError:
            pass
        path = self.path_for(machine_id)
        content = f"API_TOKEN={token}\nMODEL_ID={model_id}\n"
        # 0600 from creation, not after the write.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
        finally:
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        return path

    def exists(self, machine_id: str) -> bool:
        return self.path_for(machine_id).is_file()

    def clear(self, machine_id: str) -> None:
        try:
            self.path_for(machine_id).unlink()
        except FileNotFoundError:
            pass
