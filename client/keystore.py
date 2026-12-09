from __future__ import annotations

import hashlib
import io
import json
import os
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import tenseal as ts

from .crypto import KEY_FILES, SECRET_FILE, CryptoError, KeyBundle

ACCOUNT_FILE = "account.json"
FORMAT_VERSION = 1
USER_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
MAX_IMPORT_BYTES = 64 * 1024 * 1024


def validate_user_id(user_id: str) -> str:
    if not isinstance(user_id, str) or not USER_ID_PATTERN.fullmatch(user_id):
        raise CryptoError("user_id must match ^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$.")
    return user_id


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_private(path: Path, data: bytes, mode: int) -> None:
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


class KeyStore:
    """Local, client-only storage of account parameters and keys."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)

    def _dir(self, user_id: str) -> Path:
        return self.root / validate_user_id(user_id)

    def exists(self, user_id: str) -> bool:
        return (self._dir(user_id) / ACCOUNT_FILE).is_file()

    def list_accounts(self) -> list[dict]:
        if not self.root.is_dir():
            return []
        accounts = []
        for entry in sorted(self.root.iterdir()):
            meta_path = entry / ACCOUNT_FILE
            if entry.is_dir() and meta_path.is_file():
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                accounts.append(
                    {"user_id": meta["user_id"], "profile": meta["profile"], "created_at": meta["created_at"]}
                )
        return accounts

    def save(self, user_id: str, profile_name: str, bundle: KeyBundle, *, created_at: str | None = None) -> dict:
        directory = self._dir(user_id)
        directory.mkdir(parents=True, exist_ok=True)
        os.chmod(directory, 0o700)
        files = bundle.as_files()
        for name, data in files.items():
            _write_private(directory / name, data, 0o600 if name == SECRET_FILE else 0o644)
        meta = {
            "format_version": FORMAT_VERSION,
            "library": f"tenseal {ts.__version__}",
            "user_id": user_id,
            "profile": profile_name,
            "created_at": created_at or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "files": {name: _sha256(data) for name, data in files.items()},
        }
        _write_private(directory / ACCOUNT_FILE, json.dumps(meta, indent=2).encode("utf-8"), 0o644)
        return meta

    def load(self, user_id: str) -> tuple[dict, KeyBundle]:
        directory = self._dir(user_id)
        meta_path = directory / ACCOUNT_FILE
        if not meta_path.is_file():
            raise CryptoError(f'No local keys for user_id "{user_id}".')
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        files = {}
        for name in KEY_FILES:
            data = (directory / name).read_bytes()
            if _sha256(data) != meta["files"].get(name):
                raise CryptoError(f"{name} checksum does not match {ACCOUNT_FILE}.")
            files[name] = data
        return meta, KeyBundle.from_files(files)

    def read_file(self, user_id: str, name: str) -> bytes:
        if name not in (*KEY_FILES, ACCOUNT_FILE):
            raise CryptoError(f"Unknown key file {name}.")
        path = self._dir(user_id) / name
        if not path.is_file():
            raise CryptoError(f'No local keys for user_id "{user_id}".')
        return path.read_bytes()

    def export_zip(self, user_id: str) -> bytes:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as zf:
            for name in (ACCOUNT_FILE, *KEY_FILES):
                zf.writestr(name, self.read_file(user_id, name))
        return buffer.getvalue()


def read_zip(data: bytes) -> tuple[dict | None, dict[str, bytes]]:
    """Extract account.json and the key files from an exported bundle, ignoring any other entry."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise CryptoError("Bundle is not a valid zip file.") from exc
    files: dict[str, bytes] = {}
    meta = None
    with zf:
        total = 0
        for info in zf.infolist():
            name = Path(info.filename).name
            if name not in (*KEY_FILES, ACCOUNT_FILE):
                continue
            total += info.file_size
            if total > MAX_IMPORT_BYTES:
                raise CryptoError("Bundle is too large.")
            content = zf.read(info)
            if name == ACCOUNT_FILE:
                try:
                    meta = json.loads(content.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise CryptoError(f"{ACCOUNT_FILE} is not valid JSON.") from exc
            else:
                files[name] = content
    return meta, files
